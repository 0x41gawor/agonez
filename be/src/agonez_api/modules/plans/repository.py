import re
from dataclasses import dataclass
from typing import Any, cast

from psycopg import errors
from psycopg.types.json import Jsonb

from agonez_api.core.database import DatabasePool
from agonez_api.modules.plans.analysis.schemas import (
    PlanAIImportDocument,
    PlanAIImportProgressionModel,
)
from agonez_api.modules.plans.exceptions import (
    PlanConflictError,
    PlanDomainValidationError,
    PlanDraftNotFoundError,
    PlanImageNotFoundError,
    PlanInUseError,
    PlanNotFoundError,
    PlanRevisionNotFoundError,
    PlanScopeError,
)
from agonez_api.modules.plans.schemas import PlanCreate, PlanDraftUpdate

Row = dict[str, Any]

# Entity -> {source row id: copied row id}, as returned by plans.copy_revision_tree.
RevisionCopyMap = dict[str, dict[int, int]]

RUN_PLAN_DELETE_DETAIL = "Run plans are deleted together with their plan run"


def _import_progression_model_slug(
    value: PlanAIImportProgressionModel | str,
) -> str:
    """Normalize legacy V2 objects and compact V3 slug references."""
    return value if isinstance(value, str) else value.slug


@dataclass(frozen=True)
class DraftRows:
    """One revision of a plan as flat rows (the name predates non-draft revisions).

    ``header`` carries the plan's identity fields (``id``, ``name``, ``description``, ``accent``,
    ``image_checksum``, ``scope``, ``source_plan_id``, ``plan_run_id``) and the revision's
    (``revision_id``, ``revision_no``, ``lock_version``, ``revision_status``).
    """

    header: Row
    days: list[Row]
    workout_units: list[Row]
    slots: list[Row]
    target_muscles: list[Row]
    variants: list[Row]
    sets: list[Row]


@dataclass(frozen=True)
class AnalysisSourceRows:
    draft: DraftRows
    exercises: list[Row]
    muscles: list[Row]


class PlanRepository:
    """Relational persistence and transactional reconciliation for plan drafts."""

    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    async def create_plan(self, payload: PlanCreate) -> DraftRows:
        async with self._pool.connection() as connection:
            async with connection.transaction():
                plan = await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.workout_plans (name, description, scope)
                    VALUES (%s, %s, 'library')
                    RETURNING id
                    """,
                    (payload.name, payload.description),
                )
                await self._execute(
                    connection,
                    """
                    INSERT INTO plans.plan_revisions (plan_id, revision_no, status)
                    VALUES (%s, 1, 'DRAFT')
                    """,
                    (plan["id"],),
                )
                return await self._load_draft_rows(connection, cast(int, plan["id"]))

    async def import_plan(self, payload: PlanAIImportDocument) -> DraftRows:
        """Create a complete draft from the public AI interchange format atomically."""
        async with self._pool.connection() as connection:
            async with connection.transaction():
                exercise_ids = await self._resolve_catalog_slugs(
                    connection,
                    table="core.exercises",
                    slugs={
                        exercise.slug
                        for day in payload.days
                        for exercise in day.exercises
                    },
                    entity_label="exercise",
                )
                await self._validate_progression_model_slugs(
                    connection,
                    {
                        _import_progression_model_slug(exercise.progression_model)
                        for day in payload.days
                        for exercise in day.exercises
                        if exercise.progression_model is not None
                    },
                )
                plan = await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.workout_plans (name, description, scope)
                    VALUES (%s, NULL, 'library')
                    RETURNING id
                    """,
                    (payload.plan_name,),
                )
                revision = await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.plan_revisions (plan_id, revision_no, status)
                    VALUES (%s, 1, 'DRAFT')
                    RETURNING id
                    """,
                    (plan["id"],),
                )

                weekday_numbers = {
                    "Monday": 1,
                    "Tuesday": 2,
                    "Wednesday": 3,
                    "Thursday": 4,
                    "Friday": 5,
                    "Saturday": 6,
                    "Sunday": 7,
                }
                inferred_roles = (
                    "PRIMARY_PROGRESSIVE",
                    "SECONDARY_PROGRESSIVE",
                )
                for day_index, day in enumerate(payload.days):
                    inserted_day = await self._fetch_one(
                        connection,
                        """
                        INSERT INTO plans.day_prescriptions
                            (revision_id, ordinal, weekday, name, description)
                        VALUES (%s, %s, %s, %s, NULL)
                        RETURNING id
                        """,
                        (
                            revision["id"],
                            day_index,
                            weekday_numbers.get(day.weekday) if day.weekday else None,
                            day.name,
                        ),
                    )
                    if day.rest:
                        continue

                    unit = await self._fetch_one(
                        connection,
                        """
                        INSERT INTO plans.workout_unit_prescriptions
                            (day_id, name, description, warmup_notes, stretch_notes)
                        VALUES (%s, %s, NULL, NULL, NULL)
                        RETURNING id
                        """,
                        (inserted_day["id"], day.name),
                    )
                    for exercise_index, exercise in enumerate(day.exercises):
                        role = (
                            inferred_roles[exercise_index]
                            if exercise_index < len(inferred_roles)
                            else "ACCESSORY"
                        )
                        slot = await self._fetch_one(
                            connection,
                            """
                            INSERT INTO plans.exercise_slots
                            (
                                workout_unit_id, ordinal, name, description,
                                goal, role, volume_axis
                            )
                            VALUES (%s, %s, %s, NULL, NULL, %s, NULL)
                            RETURNING id
                            """,
                            (unit["id"], exercise_index, exercise.name, role),
                        )
                        variant = await self._fetch_one(
                            connection,
                            """
                            INSERT INTO plans.exercise_variants
                                (
                                    slot_id, ordinal, variant_type, exercise_id,
                                    progression_model_slug, progression_id,
                                    load_step_kg,
                                    active_working_set_min, active_working_set_max
                                )
                            VALUES (%s, 0, 'DEFAULT', %s, %s, %s, %s, %s, %s)
                            RETURNING id
                            """,
                            (
                                slot["id"],
                                exercise_ids[exercise.slug],
                                _import_progression_model_slug(exercise.progression_model)
                                if exercise.progression_model is not None
                                else None,
                                exercise.progression_id,
                                exercise.load_step_kg,
                                exercise.active_working_sets.min
                                if exercise.active_working_sets is not None
                                else None,
                                exercise.active_working_sets.max
                                if exercise.active_working_sets is not None
                                else None,
                            ),
                        )
                        for set_index, set_prescription in enumerate(exercise.sets):
                            await self._fetch_one(
                                connection,
                                """
                                INSERT INTO plans.set_infra_prescriptions
                                    (
                                        exercise_variant_id, ordinal, rep_min,
                                        rep_max, rep_range_semantics, rir, role,
                                        load_spec, min_volume_level
                                    )
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0)
                                RETURNING id
                                """,
                                (
                                    variant["id"],
                                    set_index,
                                    set_prescription.reps.min,
                                    set_prescription.reps.max,
                                    set_prescription.reps.semantics.value,
                                    set_prescription.rir.value,
                                    set_prescription.role.value,
                                    Jsonb(set_prescription.load_spec.model_dump(mode="json")),
                                ),
                            )

                return await self._load_draft_rows(connection, cast(int, plan["id"]))

    async def duplicate_plan(
        self,
        plan_id: int,
        *,
        name: str | None = None,
        source_revision_id: int | None = None,
    ) -> DraftRows:
        """Copy one revision of a plan into a new library plan; returns the new draft.

        ``source_revision_id`` (default: the DRAFT) must be a revision of ``plan_id``.
        ``name`` is used as given; the default follows the "<name> copy" rule. The new plan
        records ``source_plan_id`` only when ``plan_id`` is a run plan (promotion to My
        Plans). Identity fields and the cover are the plan's current ones: they are not
        revision-scoped.
        """
        async with self._pool.connection() as connection:
            async with connection.transaction():
                source_plan = await self._fetch_optional(
                    connection,
                    """
                    SELECT id, name, description, accent::text AS accent, scope::text AS scope
                    FROM plans.workout_plans
                    WHERE id = %s
                    FOR SHARE
                    """,
                    (plan_id,),
                )
                if source_plan is None:
                    raise PlanNotFoundError(plan_id)

                if source_revision_id is None:
                    source_revision = await self._find_draft_revision(connection, plan_id)
                else:
                    source_revision = await self._find_plan_revision(
                        connection, plan_id, source_revision_id
                    )
                if name is None:
                    # Run plans repeat their library plan's name and are not shown in My
                    # Plans, so only library names make a duplicate name taken.
                    existing_names = await self._fetch_all(
                        connection,
                        "SELECT name FROM plans.workout_plans WHERE scope = 'library'",
                    )
                    name = self._duplicate_plan_name(
                        cast(str, source_plan["name"]),
                        [cast(str, row["name"]) for row in existing_names],
                    )
                plan = await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.workout_plans
                        (name, description, accent, scope, source_plan_id)
                    VALUES (%s, %s, %s, 'library', %s)
                    RETURNING id
                    """,
                    (
                        name,
                        source_plan["description"],
                        source_plan["accent"],
                        plan_id if source_plan["scope"] == "run" else None,
                    ),
                )
                revision = await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.plan_revisions
                        (plan_id, revision_no, status, based_on_revision_id)
                    VALUES (%s, 1, 'DRAFT', %s)
                    RETURNING id
                    """,
                    (plan["id"], source_revision["id"]),
                )
                await self._execute(
                    connection,
                    """
                    INSERT INTO plans.plan_images
                        (plan_id, content_type, byte_size, checksum, data)
                    SELECT %s, content_type, byte_size, checksum, data
                    FROM plans.plan_images
                    WHERE plan_id = %s
                    """,
                    (plan["id"], plan_id),
                )
                await copy_revision(
                    connection,
                    cast(int, source_revision["id"]),
                    cast(int, revision["id"]),
                    regenerate_progression_ids=True,
                )
                return await self._load_draft_rows(connection, cast(int, plan["id"]))

    @staticmethod
    def _duplicate_plan_name(source_name: str, existing_names: list[str]) -> str:
        root = re.sub(r" copy(?: \d+)?$", "", source_name.strip(), flags=re.IGNORECASE)
        normalized_names = {name.strip().casefold() for name in existing_names}
        copy_number = 1
        while True:
            suffix = " copy" if copy_number == 1 else f" copy {copy_number}"
            candidate = f"{root[: 200 - len(suffix)].rstrip()}{suffix}"
            if candidate.casefold() not in normalized_names:
                return candidate
            copy_number += 1

    async def list_plans(self) -> list[Row]:
        async with self._pool.connection() as connection:
            return await self._fetch_all(
                connection,
                """
                SELECT
                    p.id,
                    p.name,
                    p.description,
                    p.accent::text AS accent,
                    image.checksum AS image_checksum,
                    p.scope::text AS scope,
                    p.source_plan_id,
                    p.created_at,
                    p.updated_at,
                    draft.id AS draft_revision_id,
                    draft.lock_version AS draft_lock_version
                FROM plans.workout_plans AS p
                LEFT JOIN plans.plan_revisions AS draft
                    ON draft.plan_id = p.id AND draft.status = 'DRAFT'
                LEFT JOIN plans.plan_images AS image ON image.plan_id = p.id
                WHERE p.scope = 'library'
                ORDER BY p.updated_at DESC, p.id DESC
                """,
            )

    async def list_progression_models(self, *, locale: str = "en") -> list[Row]:
        async with self._pool.connection() as connection:
            return await self._fetch_all(
                connection,
                """
                SELECT
                    model.slug,
                    model.display_order,
                    COALESCE(translation.name, model.name) AS name,
                    COALESCE(translation.name_full, model.name_full) AS name_full,
                    COALESCE(translation.when_to_use, model.when_to_use) AS when_to_use,
                    COALESCE(translation.how_to_apply, model.how_to_apply) AS how_to_apply
                FROM core.progression_models AS model
                LEFT JOIN core.progression_model_translations AS translation
                    ON translation.progression_model_slug = model.slug
                    AND translation.locale = %s
                ORDER BY model.display_order, model.slug
                """,
                (locale,),
            )

    async def get_plan(self, plan_id: int) -> tuple[Row, list[Row]]:
        async with self._pool.connection() as connection:
            plan = await self._fetch_optional(
                connection,
                """
                SELECT
                    p.id,
                    p.name,
                    p.description,
                    p.accent::text AS accent,
                    image.checksum AS image_checksum,
                    p.scope::text AS scope,
                    p.source_plan_id,
                    run.id AS plan_run_id,
                    p.created_at,
                    p.updated_at
                FROM plans.workout_plans AS p
                LEFT JOIN plans.plan_images AS image ON image.plan_id = p.id
                LEFT JOIN exec.plan_runs AS run ON run.run_plan_id = p.id
                WHERE p.id = %s
                """,
                (plan_id,),
            )
            if plan is None:
                raise PlanNotFoundError(plan_id)
            revisions = await self._fetch_all(
                connection,
                """
                SELECT
                    id,
                    revision_no,
                    status::text AS status,
                    lock_version,
                    based_on_revision_id,
                    created_at,
                    updated_at,
                    released_at
                FROM plans.plan_revisions
                WHERE plan_id = %s
                ORDER BY revision_no DESC
                """,
                (plan_id,),
            )
            return plan, revisions

    async def delete_plan(self, plan_id: int) -> None:
        """Delete a library plan with all its revisions, rows and cover image.

        A run plan is deleted only together with its run (``PlanScopeError``). A library plan
        whose rows a run still references (runs created before run plans existed) is refused
        by the RESTRICT foreign keys from ``exec``; that becomes ``PlanInUseError``.
        """
        async with self._pool.connection() as connection:
            try:
                async with connection.transaction():
                    plan = await self._fetch_optional(
                        connection,
                        """
                        SELECT scope::text AS scope
                        FROM plans.workout_plans
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (plan_id,),
                    )
                    if plan is None:
                        raise PlanNotFoundError(plan_id)
                    if plan["scope"] != "library":
                        raise PlanScopeError(RUN_PLAN_DELETE_DETAIL)
                    await self._execute(
                        connection,
                        """
                        DELETE FROM plans.workout_plans
                        WHERE id = %s AND scope = 'library'
                        """,
                        (plan_id,),
                    )
            except errors.ForeignKeyViolation as error:
                raise PlanInUseError(plan_id) from error

    async def get_plan_image(self, plan_id: int) -> Row:
        """Return the stored image bytes with their metadata."""
        async with self._pool.connection() as connection:
            row = await self._fetch_optional(
                connection,
                """
                SELECT content_type, byte_size, checksum, data, updated_at
                FROM plans.plan_images
                WHERE plan_id = %s
                """,
                (plan_id,),
            )
            if row is None:
                raise PlanImageNotFoundError(plan_id)
            return row

    async def save_plan_image(
        self,
        plan_id: int,
        *,
        content_type: str,
        data: bytes,
        checksum: str,
    ) -> Row:
        """Replace the plan's cover image. One image per plan, so this is an upsert."""
        async with self._pool.connection() as connection:
            async with connection.transaction():
                plan = await self._fetch_optional(
                    connection,
                    "SELECT id FROM plans.workout_plans WHERE id = %s FOR UPDATE",
                    (plan_id,),
                )
                if plan is None:
                    raise PlanNotFoundError(plan_id)
                return await self._fetch_one(
                    connection,
                    """
                    INSERT INTO plans.plan_images
                        (plan_id, content_type, byte_size, checksum, data)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (plan_id) DO UPDATE
                    SET content_type = EXCLUDED.content_type,
                        byte_size = EXCLUDED.byte_size,
                        checksum = EXCLUDED.checksum,
                        data = EXCLUDED.data,
                        updated_at = now()
                    RETURNING content_type, byte_size, checksum, updated_at
                    """,
                    (plan_id, content_type, len(data), checksum, data),
                )

    async def delete_plan_image(self, plan_id: int) -> None:
        async with self._pool.connection() as connection:
            row = await self._fetch_optional(
                connection,
                "DELETE FROM plans.plan_images WHERE plan_id = %s RETURNING plan_id",
                (plan_id,),
            )
            if row is None:
                raise PlanImageNotFoundError(plan_id)

    async def get_draft(self, plan_id: int) -> DraftRows:
        async with self._pool.connection() as connection:
            plan_exists = await self._fetch_optional(
                connection,
                "SELECT id FROM plans.workout_plans WHERE id = %s",
                (plan_id,),
            )
            if plan_exists is None:
                raise PlanNotFoundError(plan_id)
            return await self._load_draft_rows(connection, plan_id)

    async def get_analysis_source(self, plan_id: int) -> AnalysisSourceRows:
        """Load a consistent, read-only draft and catalog snapshot for analysis."""
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await self._execute(
                    connection,
                    "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY",
                )
                plan_exists = await self._fetch_optional(
                    connection,
                    "SELECT id FROM plans.workout_plans WHERE id = %s",
                    (plan_id,),
                )
                if plan_exists is None:
                    raise PlanNotFoundError(plan_id)
                draft = await self._load_draft_rows(connection, plan_id)
                exercise_slugs = sorted({cast(str, row["exercise_slug"]) for row in draft.variants})
                exercises: list[Row] = []
                if exercise_slugs:
                    exercises = await self._fetch_all(
                        connection,
                        """
                        SELECT
                            exercise.id AS exercise_id,
                            exercise.slug AS exercise_slug,
                            COALESCE(
                                NULLIF(exercise.name_full, ''), exercise.name
                            ) AS exercise_name,
                            engine.etu_vector,
                            engine.active_tension_exposure_vector,
                            engine.muscle_recovery_cost_modifier_vector,
                            engine.joint_load_exposure_vector
                        FROM core.exercises AS exercise
                        LEFT JOIN engine.exercises AS engine ON engine.slug = exercise.slug
                        WHERE exercise.slug = ANY(%s)
                        ORDER BY exercise.slug
                        """,
                        (exercise_slugs,),
                    )
                muscles = await self._fetch_all(
                    connection,
                    """
                    SELECT slug, pcsa_projected_fcsa_cm2
                    FROM core.muscles
                    ORDER BY slug
                    """,
                )
                return AnalysisSourceRows(
                    draft=draft,
                    exercises=exercises,
                    muscles=muscles,
                )

    async def save_draft(self, plan_id: int, payload: PlanDraftUpdate) -> DraftRows:
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await self._execute(connection, "SET CONSTRAINTS ALL DEFERRED")
                plan = await self._fetch_optional(
                    connection,
                    "SELECT id FROM plans.workout_plans WHERE id = %s FOR UPDATE",
                    (plan_id,),
                )
                if plan is None:
                    raise PlanNotFoundError(plan_id)

                revision = await self._fetch_optional(
                    connection,
                    """
                    SELECT id, revision_no, lock_version
                    FROM plans.plan_revisions
                    WHERE plan_id = %s AND status = 'DRAFT'
                    FOR UPDATE
                    """,
                    (plan_id,),
                )
                if revision is None:
                    raise PlanDraftNotFoundError(plan_id)
                self._validate_draft_identity(plan_id, payload, revision)
                current_version = cast(int, revision["lock_version"])
                if payload.lock_version != current_version:
                    raise PlanConflictError(
                        submitted_lock_version=payload.lock_version,
                        current_lock_version=current_version,
                    )
                # After the stale-version check: a run plan's Apply renumbers the draft and
                # bumps its lock version, and an editor still holding it must get the 409
                # that makes it reload (04 §3), not a validation error.
                if payload.revision_no != revision["revision_no"]:
                    raise PlanDomainValidationError(
                        "Payload revision_no is not this plan's draft revision"
                    )

                existing = await self._load_draft_rows(connection, plan_id)
                submitted_ids = self._validate_nested_ids(payload, existing)
                exercise_ids = await self._resolve_catalog_slugs(
                    connection,
                    table="core.exercises",
                    slugs={
                        variant.exercise_slug
                        for day in payload.days
                        if day.workout_unit is not None
                        for slot in day.workout_unit.exercise_slots
                        for variant in slot.variants
                    },
                    entity_label="exercise",
                )
                muscle_ids = await self._resolve_catalog_slugs(
                    connection,
                    table="core.muscles",
                    slugs={
                        slug
                        for day in payload.days
                        if day.workout_unit is not None
                        for slot in day.workout_unit.exercise_slots
                        for slug in slot.target_muscle_slugs
                    },
                    entity_label="muscle",
                )
                await self._validate_progression_model_slugs(
                    connection,
                    {
                        variant.progression_model_slug
                        for day in payload.days
                        if day.workout_unit is not None
                        for slot in day.workout_unit.exercise_slots
                        for variant in slot.variants
                        if variant.progression_model_slug is not None
                    },
                )

                await self._execute(
                    connection,
                    """
                    UPDATE plans.workout_plans
                    SET name = %s,
                        description = %s,
                        accent = %s,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (
                        payload.name,
                        payload.description,
                        payload.accent.value if payload.accent else None,
                        plan_id,
                    ),
                )

                existing_variant_ids = [row["id"] for row in existing.variants]
                if existing_variant_ids:
                    await self._execute(
                        connection,
                        """
                        UPDATE plans.exercise_variants
                        SET variant_type = 'FALLBACK'
                        WHERE id = ANY(%s)
                        """,
                        (existing_variant_ids,),
                    )

                revision_id = cast(int, revision["id"])
                for day in payload.days:
                    day_id = await self._upsert_day(connection, revision_id, day)
                    if day.workout_unit is None:
                        continue
                    unit_id = await self._upsert_workout_unit(connection, day_id, day.workout_unit)
                    for slot in day.workout_unit.exercise_slots:
                        slot_id = await self._upsert_slot(connection, unit_id, slot)
                        await self._replace_target_muscles(
                            connection,
                            slot_id,
                            [muscle_ids[slug] for slug in slot.target_muscle_slugs],
                        )
                        for variant in slot.variants:
                            variant_id = await self._upsert_variant(
                                connection,
                                slot_id,
                                exercise_ids[variant.exercise_slug],
                                variant,
                            )
                            for set_prescription in variant.sets:
                                await self._upsert_set(
                                    connection,
                                    variant_id,
                                    set_prescription,
                                )

                # Delete only after retained children have been updated/reparented. This
                # prevents an omitted old parent from cascading a submitted stable ID.
                await self._delete_omitted(connection, existing, submitted_ids)
                await self._execute(
                    connection,
                    """
                    UPDATE plans.plan_revisions
                    SET lock_version = lock_version + 1, updated_at = now()
                    WHERE id = %s
                    """,
                    (revision_id,),
                )
                return await self._load_draft_rows(connection, plan_id)

    @staticmethod
    def _validate_draft_identity(plan_id: int, payload: PlanDraftUpdate, revision: Row) -> None:
        if payload.id != plan_id:
            raise PlanDomainValidationError(
                f"Payload plan id {payload.id} does not match route plan id {plan_id}"
            )
        if payload.revision_id != revision["id"]:
            raise PlanDomainValidationError("Payload revision_id is not this plan's draft revision")

    @staticmethod
    def _validate_nested_ids(
        payload: PlanDraftUpdate,
        existing: DraftRows,
    ) -> dict[str, set[int]]:
        existing_ids = {
            "days": {cast(int, row["id"]) for row in existing.days},
            "workout_units": {cast(int, row["id"]) for row in existing.workout_units},
            "slots": {cast(int, row["id"]) for row in existing.slots},
            "variants": {cast(int, row["id"]) for row in existing.variants},
            "sets": {cast(int, row["id"]) for row in existing.sets},
        }
        submitted: dict[str, list[int]] = {
            "days": [],
            "workout_units": [],
            "slots": [],
            "variants": [],
            "sets": [],
        }
        for day in payload.days:
            if day.id is not None:
                submitted["days"].append(day.id)
            if day.workout_unit is None:
                continue
            if day.workout_unit.id is not None:
                submitted["workout_units"].append(day.workout_unit.id)
            for slot in day.workout_unit.exercise_slots:
                if slot.id is not None:
                    submitted["slots"].append(slot.id)
                for variant in slot.variants:
                    if variant.id is not None:
                        submitted["variants"].append(variant.id)
                    for set_prescription in variant.sets:
                        if set_prescription.id is not None:
                            submitted["sets"].append(set_prescription.id)

        result: dict[str, set[int]] = {}
        labels = {
            "days": "day",
            "workout_units": "workout unit",
            "slots": "exercise slot",
            "variants": "exercise variant",
            "sets": "set prescription",
        }
        for key, values in submitted.items():
            if len(values) != len(set(values)):
                raise PlanDomainValidationError(f"Duplicate {labels[key]} id in submitted draft")
            foreign_ids = set(values) - existing_ids[key]
            if foreign_ids:
                value = min(foreign_ids)
                raise PlanDomainValidationError(
                    f"{labels[key].capitalize()} id {value} does not belong to this draft"
                )
            result[key] = set(values)
        return result

    async def _resolve_catalog_slugs(
        self,
        connection: Any,
        *,
        table: str,
        slugs: set[str],
        entity_label: str,
    ) -> dict[str, int]:
        if not slugs:
            return {}
        rows = await self._fetch_all(
            connection,
            f"SELECT id, slug FROM {table} WHERE slug = ANY(%s)",
            (list(slugs),),
        )
        resolved = {cast(str, row["slug"]): cast(int, row["id"]) for row in rows}
        missing = sorted(slugs - resolved.keys())
        if missing:
            raise PlanDomainValidationError(
                f"Unknown {entity_label} slug{'s' if len(missing) > 1 else ''}: "
                + ", ".join(missing)
            )
        return resolved

    async def _validate_progression_model_slugs(
        self,
        connection: Any,
        slugs: set[str],
    ) -> None:
        if not slugs:
            return
        rows = await self._fetch_all(
            connection,
            "SELECT slug FROM core.progression_models WHERE slug = ANY(%s)",
            (list(slugs),),
        )
        resolved = {cast(str, row["slug"]) for row in rows}
        missing = sorted(slugs - resolved)
        if missing:
            raise PlanDomainValidationError(
                f"Unknown progression model slug{'s' if len(missing) > 1 else ''}: "
                + ", ".join(missing)
            )

    async def _delete_omitted(
        self,
        connection: Any,
        existing: DraftRows,
        submitted_ids: dict[str, set[int]],
    ) -> None:
        tables_and_rows = (
            ("plans.set_infra_prescriptions", "sets", existing.sets),
            ("plans.exercise_variants", "variants", existing.variants),
            ("plans.exercise_slots", "slots", existing.slots),
            ("plans.workout_unit_prescriptions", "workout_units", existing.workout_units),
            ("plans.day_prescriptions", "days", existing.days),
        )
        for table, key, rows in tables_and_rows:
            omitted = [row["id"] for row in rows if row["id"] not in submitted_ids[key]]
            if omitted:
                await self._execute(
                    connection,
                    f"DELETE FROM {table} WHERE id = ANY(%s)",
                    (omitted,),
                )

    async def _upsert_day(self, connection: Any, revision_id: int, day: Any) -> int:
        if day.id is None:
            row = await self._fetch_one(
                connection,
                """
                INSERT INTO plans.day_prescriptions
                    (revision_id, ordinal, weekday, name, description, icon)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    revision_id,
                    day.ordinal,
                    day.weekday,
                    day.name,
                    day.description,
                    day.icon.value if day.icon else None,
                ),
            )
            return cast(int, row["id"])
        await self._execute(
            connection,
            """
            UPDATE plans.day_prescriptions
            SET revision_id = %s,
                ordinal = %s,
                weekday = %s,
                name = %s,
                description = %s,
                icon = %s
            WHERE id = %s
            """,
            (
                revision_id,
                day.ordinal,
                day.weekday,
                day.name,
                day.description,
                day.icon.value if day.icon else None,
                day.id,
            ),
        )
        return cast(int, day.id)

    async def _upsert_workout_unit(self, connection: Any, day_id: int, unit: Any) -> int:
        values = (day_id, unit.name, unit.description, unit.warmup_notes, unit.stretch_notes)
        if unit.id is None:
            row = await self._fetch_one(
                connection,
                """
                INSERT INTO plans.workout_unit_prescriptions
                    (day_id, name, description, warmup_notes, stretch_notes)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                values,
            )
            return cast(int, row["id"])
        await self._execute(
            connection,
            """
            UPDATE plans.workout_unit_prescriptions
            SET day_id = %s, name = %s, description = %s,
                warmup_notes = %s, stretch_notes = %s
            WHERE id = %s
            """,
            (*values, unit.id),
        )
        return cast(int, unit.id)

    async def _upsert_slot(self, connection: Any, unit_id: int, slot: Any) -> int:
        values = (
            unit_id,
            slot.ordinal,
            slot.name,
            slot.description,
            slot.goal,
            slot.role.value,
            slot.volume_axis,
            slot.loading_mode.value,
            [mode.value for mode in slot.loading_cycle] if slot.loading_cycle else None,
        )
        if slot.id is None:
            row = await self._fetch_one(
                connection,
                """
                INSERT INTO plans.exercise_slots
                    (
                        workout_unit_id, ordinal, name, description, goal, role, volume_axis,
                        loading_mode, loading_cycle
                    )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::plans.loading_mode[])
                RETURNING id
                """,
                values,
            )
            return cast(int, row["id"])
        await self._execute(
            connection,
            """
            UPDATE plans.exercise_slots
            SET workout_unit_id = %s, ordinal = %s, name = %s, description = %s,
                goal = %s, role = %s, volume_axis = %s, loading_mode = %s,
                loading_cycle = %s::plans.loading_mode[]
            WHERE id = %s
            """,
            (*values, slot.id),
        )
        return cast(int, slot.id)

    async def _replace_target_muscles(
        self,
        connection: Any,
        slot_id: int,
        muscle_ids: list[int],
    ) -> None:
        if muscle_ids:
            await self._execute(
                connection,
                """
                DELETE FROM plans.exercise_slot_target_muscles
                WHERE slot_id = %s AND NOT (muscle_id = ANY(%s))
                """,
                (slot_id, muscle_ids),
            )
            for muscle_id in muscle_ids:
                await self._execute(
                    connection,
                    """
                    INSERT INTO plans.exercise_slot_target_muscles (slot_id, muscle_id)
                    VALUES (%s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (slot_id, muscle_id),
                )
            return
        await self._execute(
            connection,
            "DELETE FROM plans.exercise_slot_target_muscles WHERE slot_id = %s",
            (slot_id,),
        )

    async def _upsert_variant(
        self,
        connection: Any,
        slot_id: int,
        exercise_id: int,
        variant: Any,
    ) -> int:
        values = (
            slot_id,
            variant.ordinal,
            variant.variant_type.value,
            exercise_id,
            variant.progression_model_slug,
            variant.progression_id,
            variant.load_step_kg,
            variant.active_working_sets.min if variant.active_working_sets else None,
            variant.active_working_sets.max if variant.active_working_sets else None,
        )
        if variant.id is None:
            row = await self._fetch_one(
                connection,
                """
                INSERT INTO plans.exercise_variants
                    (
                        slot_id, ordinal, variant_type, exercise_id,
                        progression_model_slug, progression_id,
                        load_step_kg,
                        active_working_set_min, active_working_set_max
                    )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                values,
            )
            return cast(int, row["id"])
        await self._execute(
            connection,
            """
            UPDATE plans.exercise_variants
            SET slot_id = %s, ordinal = %s, variant_type = %s, exercise_id = %s,
                progression_model_slug = %s, progression_id = %s,
                load_step_kg = %s,
                active_working_set_min = %s, active_working_set_max = %s
            WHERE id = %s
            """,
            (*values, variant.id),
        )
        return cast(int, variant.id)

    async def _upsert_set(self, connection: Any, variant_id: int, item: Any) -> int:
        values = (
            variant_id,
            item.ordinal,
            item.reps.min,
            item.reps.max,
            item.reps.semantics.value,
            item.rir.value,
            item.role.value,
            Jsonb(item.load_spec.model_dump(mode="json")),
            item.min_volume_level,
            item.loading_mode.value if item.loading_mode else None,
            [mode.value for mode in item.loading_cycle] if item.loading_cycle else None,
        )
        if item.id is None:
            row = await self._fetch_one(
                connection,
                """
                INSERT INTO plans.set_infra_prescriptions
                    (
                        exercise_variant_id, ordinal, rep_min, rep_max,
                        rep_range_semantics, rir, role, load_spec, min_volume_level,
                        loading_mode, loading_cycle
                    )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::plans.loading_mode[])
                RETURNING id
                """,
                values,
            )
            return cast(int, row["id"])
        await self._execute(
            connection,
            """
            UPDATE plans.set_infra_prescriptions
            SET exercise_variant_id = %s, ordinal = %s, rep_min = %s, rep_max = %s,
                rep_range_semantics = %s, rir = %s, role = %s, load_spec = %s,
                min_volume_level = %s, loading_mode = %s,
                loading_cycle = %s::plans.loading_mode[]
            WHERE id = %s
            """,
            (*values, item.id),
        )
        return cast(int, item.id)

    async def _find_draft_revision(self, connection: Any, plan_id: int) -> Row:
        revision = await self._fetch_optional(
            connection,
            """
            SELECT id
            FROM plans.plan_revisions
            WHERE plan_id = %s AND status = 'DRAFT'
            """,
            (plan_id,),
        )
        if revision is None:
            raise PlanDraftNotFoundError(plan_id)
        return revision

    async def _find_plan_revision(self, connection: Any, plan_id: int, revision_id: int) -> Row:
        """A revision of this plan; another plan's revision is refused like an unknown id."""
        revision = await self._fetch_optional(
            connection,
            """
            SELECT id
            FROM plans.plan_revisions
            WHERE id = %s AND plan_id = %s
            """,
            (revision_id, plan_id),
        )
        if revision is None:
            raise PlanDomainValidationError(
                f"source_revision_id {revision_id} does not belong to plan {plan_id}"
            )
        return revision

    async def _load_draft_rows(self, connection: Any, plan_id: int) -> DraftRows:
        revision = await self._find_draft_revision(connection, plan_id)
        return await load_revision_rows(connection, cast(int, revision["id"]))

    @staticmethod
    async def _execute(
        connection: Any,
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> None:
        async with connection.cursor() as cursor:
            await cursor.execute(query, params)

    @staticmethod
    async def _fetch_all(
        connection: Any,
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> list[Row]:
        async with connection.cursor() as cursor:
            await cursor.execute(query, params)
            return list(await cursor.fetchall())

    @classmethod
    async def _fetch_one(
        cls,
        connection: Any,
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> Row:
        row = await cls._fetch_optional(connection, query, params)
        if row is None:
            raise RuntimeError("Database query unexpectedly returned no rows")
        return row

    @staticmethod
    async def _fetch_optional(
        connection: Any,
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> Row | None:
        async with connection.cursor() as cursor:
            await cursor.execute(query, params)
            return cast(Row | None, await cursor.fetchone())


async def load_revision_rows(connection: Any, revision_id: int) -> DraftRows:
    """Load any revision of any plan (DRAFT or RELEASED) as flat rows.

    The header joins the owning run read-only (``plan_run_id``), so a run plan's editor knows
    its run. ``load_step_kg`` is the effective value: the stored step, else the default of the
    exercise's resistance source (a copy keeps the stored NULL; the API shows the same value).
    """
    fetch_all = PlanRepository._fetch_all
    header = await PlanRepository._fetch_optional(
        connection,
        """
        SELECT
            p.id,
            p.name,
            p.description,
            p.accent::text AS accent,
            image.checksum AS image_checksum,
            p.scope::text AS scope,
            p.source_plan_id,
            run.id AS plan_run_id,
            revision.id AS revision_id,
            revision.revision_no,
            revision.lock_version,
            revision.status::text AS revision_status
        FROM plans.plan_revisions AS revision
        JOIN plans.workout_plans AS p ON p.id = revision.plan_id
        LEFT JOIN plans.plan_images AS image ON image.plan_id = p.id
        LEFT JOIN exec.plan_runs AS run ON run.run_plan_id = p.id
        WHERE revision.id = %s
        """,
        (revision_id,),
    )
    if header is None:
        raise PlanRevisionNotFoundError(revision_id)
    days = await fetch_all(
        connection,
        """
        SELECT id, revision_id, ordinal, weekday, name, description, icon::text AS icon
        FROM plans.day_prescriptions
        WHERE revision_id = %s
        ORDER BY ordinal, id
        """,
        (revision_id,),
    )
    workout_units = await fetch_all(
        connection,
        """
        SELECT unit.id, unit.day_id, unit.lineage_key, unit.name, unit.description,
               unit.warmup_notes, unit.stretch_notes
        FROM plans.workout_unit_prescriptions AS unit
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY day.ordinal, unit.id
        """,
        (revision_id,),
    )
    slots = await fetch_all(
        connection,
        """
        SELECT slot.id, slot.workout_unit_id, slot.lineage_key, slot.ordinal, slot.name,
               slot.description, slot.goal, slot.role::text AS role, slot.volume_axis,
               slot.loading_mode::text AS loading_mode,
               CASE WHEN slot.loading_cycle IS NULL THEN NULL ELSE ARRAY(
                   SELECT mode::text FROM unnest(slot.loading_cycle) AS mode
               ) END AS loading_cycle
        FROM plans.exercise_slots AS slot
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY day.ordinal, slot.ordinal, slot.id
        """,
        (revision_id,),
    )
    target_muscles = await fetch_all(
        connection,
        """
        SELECT target.slot_id, target.muscle_id, muscle.slug
        FROM plans.exercise_slot_target_muscles AS target
        JOIN core.muscles AS muscle ON muscle.id = target.muscle_id
        JOIN plans.exercise_slots AS slot ON slot.id = target.slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY target.slot_id, muscle.slug
        """,
        (revision_id,),
    )
    variants = await fetch_all(
        connection,
        """
        SELECT variant.id, variant.slot_id, variant.ordinal,
               variant.variant_type::text AS variant_type,
               variant.exercise_id, exercise.slug AS exercise_slug,
               variant.progression_model_slug, variant.progression_id,
               COALESCE(
                   variant.load_step_kg,
                   rs_default.default_load_step_kg
               ) AS load_step_kg,
               variant.active_working_set_min, variant.active_working_set_max
        FROM plans.exercise_variants AS variant
        JOIN core.exercises AS exercise ON exercise.id = variant.exercise_id
        JOIN core.resistance_source_load_defaults AS rs_default
          ON rs_default.resistance_source = exercise.resistance_source
        JOIN plans.exercise_slots AS slot ON slot.id = variant.slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY variant.slot_id, variant.ordinal, variant.id
        """,
        (revision_id,),
    )
    sets = await fetch_all(
        connection,
        """
        SELECT item.id, item.exercise_variant_id, item.ordinal,
               item.rep_min, item.rep_max,
               item.rep_range_semantics::text AS rep_range_semantics,
               item.rir::text AS rir, item.role::text AS role, item.load_spec,
               item.min_volume_level,
               item.loading_mode::text AS loading_mode,
               CASE WHEN item.loading_cycle IS NULL THEN NULL ELSE ARRAY(
                   SELECT mode::text FROM unnest(item.loading_cycle) AS mode
               ) END AS loading_cycle
        FROM plans.set_infra_prescriptions AS item
        JOIN plans.exercise_variants AS variant ON variant.id = item.exercise_variant_id
        JOIN plans.exercise_slots AS slot ON slot.id = variant.slot_id
        JOIN plans.workout_unit_prescriptions AS unit ON unit.id = slot.workout_unit_id
        JOIN plans.day_prescriptions AS day ON day.id = unit.day_id
        WHERE day.revision_id = %s
        ORDER BY item.exercise_variant_id, item.ordinal, item.id
        """,
        (revision_id,),
    )
    return DraftRows(header, days, workout_units, slots, target_muscles, variants, sets)


async def copy_revision(
    connection: Any,
    source_revision_id: int,
    target_revision_id: int,
    *,
    regenerate_progression_ids: bool,
) -> RevisionCopyMap:
    """Copy a revision's tree into an existing, empty revision with ``plans.copy_revision_tree``.

    Runs in the caller's transaction. Lineage keys are always copied; progression ids are kept,
    or replaced by fresh ids that preserve sharing. Returns ``{entity: {source id: copy id}}``
    for ``day``, ``workout_unit``, ``exercise_slot``, ``exercise_variant`` and ``set_infra``.
    The function raises ``ObjectNotInPrerequisiteState`` for a non-empty target and
    ``NoDataFound`` for a missing revision.
    """
    rows = await PlanRepository._fetch_all(
        connection,
        """
        SELECT entity, source_id, target_id
        FROM plans.copy_revision_tree(%s::integer, %s::integer, %s::boolean)
        """,
        (source_revision_id, target_revision_id, regenerate_progression_ids),
    )
    copied: RevisionCopyMap = {
        entity: {}
        for entity in ("day", "workout_unit", "exercise_slot", "exercise_variant", "set_infra")
    }
    for row in rows:
        copied.setdefault(cast(str, row["entity"]), {})[cast(int, row["source_id"])] = cast(
            int, row["target_id"]
        )
    return copied
