from pathlib import Path
from typing import Any

import pytest

from agonez_api.core.media import MediaResolver
from agonez_api.modules.atlas.exceptions import AtlasEntityNotFoundError
from agonez_api.modules.atlas.service import AtlasService


class FakeRepository:
    video_links = ["https://youtu.be/1Z-aEpjdphU?si=existing"]

    async def list_exercises(self, **kwargs: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        del kwargs
        return (
            [
                {
                    "slug": "dragon_flag",
                    "name": "Dragon Flag",
                    "name_full": "Flat Bench Dragon Flag",
                    "body_part": "Core",
                    "target_category": "Core",
                    "mechanics_tier": "Secondary_Compound",
                    "resistance_source": "Bodyweight",
                    "default_load_step_kg": 2.5,
                    "execution_pattern": "Bilateral",
                    "load_capacity": 55,
                    "systemic_propulsive_fcsa_demand": 115,
                    "recommended_rep_profile": {
                        "high_load": None,
                        "moderate_load": {"min": 8, "max": 12},
                        "low_load": None,
                    },
                    "created_at": "2026-08-20T10:00:00Z",
                    "updated_at": "2026-08-21T10:00:00Z",
                    "has_engine_vectors": True,
                }
            ],
            {
                "total": 1,
                "body_part": {"Core": 1},
                "target_category": {"Core": 1},
                "mechanics_tier": {"Secondary_Compound": 1},
                "resistance_source": {"Bodyweight": 1},
            },
        )

    async def list_muscles(self, **kwargs: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        del kwargs
        return (
            [
                {
                    "slug": "latissimus_dorsi",
                    "name": "Latissimus Dorsi",
                    "display_name": "Lats",
                    "body_part": "Back",
                    "complex": "Back",
                    "mass_g": 550.0,
                    "mv_cm3": 520.0,
                    "fiber_bias_type_i": 0.5,
                    "fiber_bias_type_ii": 0.5,
                    "pcsa_projected_fcsa_cm2": 40.0,
                }
            ],
            {"total": 1, "body_part": {"Back": 1}, "complex": {"Back": 1}},
        )

    async def get_muscle(
        self,
        slug: str,
        *,
        locale: str = "en",
    ) -> dict[str, Any] | None:
        del locale
        if slug == "missing":
            return None
        return {
            "slug": slug,
            "complex": "Back",
            "pcsa_projected_fcsa_cm2": 40.0,
        }

    async def list_exercise_catalog(self, *, locale: str = "en") -> list[dict[str, Any]]:
        del locale
        return [
            {
                "slug": "dragon_flag",
                "name": "Dragon Flag",
                "name_full": "Flat Bench Dragon Flag",
                "body_part": "Core",
                "target_category": "Core",
                "mechanics_tier": "Secondary_Compound",
                "resistance_source": "Bodyweight",
                "default_load_step_kg": 2.5,
                "systemic_propulsive_fcsa_demand": 115,
                "recommended_rep_profile": {
                    "high_load": None,
                    "moderate_load": {"min": 8, "max": 12},
                    "low_load": None,
                },
            }
        ]

    async def get_exercise(
        self,
        slug: str,
        *,
        locale: str = "en",
    ) -> dict[str, Any] | None:
        del locale
        if slug == "missing":
            return None
        return {"slug": slug, "video_links": list(self.video_links)}

    async def add_exercise_video(self, *, slug: str, url: str) -> dict[str, Any] | None:
        if slug == "missing":
            return None
        self.video_links = [*self.video_links, url]
        return {"video_links": list(self.video_links)}

    async def measured_related_exercises(
        self,
        *,
        muscle_slug: str,
        locale: str = "en",
    ) -> list[dict[str, Any]]:
        del muscle_slug, locale
        return [
            {
                "slug": "neutral_grip_lat_pulldown",
                "name": "Neutral-Grip Lat Pulldown",
                "name_full": "Selectorized Neutral-Grip Lat Pulldown",
                "target_category": "Back_V",
                "mechanics_tier": "Secondary_Compound",
                "etu_cm2": 20.0,
            }
        ]

    async def fallback_related_exercises(self, **kwargs: Any) -> list[dict[str, Any]]:
        assert kwargs["target_categories"] == (
            "Back_V",
            "Back_3D",
            "Upper_Traps",
            "Serratus",
        )
        assert kwargs["excluded_slugs"] == ["neutral_grip_lat_pulldown"]
        return [
            {
                "slug": "wide_pronated_grip_pull_up",
                "name": "Wide-Grip Pull-Up",
                "name_full": "Wide Pronated-Grip Pull-Up",
                "target_category": "Back_V",
                "mechanics_tier": "Heavy_Compound",
            }
        ]


@pytest.fixture
def service(tmp_path: Path) -> AtlasService:
    exercise_dir = tmp_path / "exercises"
    muscle_dir = tmp_path / "muscles"
    (exercise_dir / "shrunk").mkdir(parents=True)
    (muscle_dir / "shrunk").mkdir(parents=True)
    (exercise_dir / "dragon_flag.png").write_bytes(b"png")
    (exercise_dir / "shrunk" / "dragon_flag.webp").write_bytes(b"webp")
    (muscle_dir / "latissimus_dorsi.png").write_bytes(b"png")
    (muscle_dir / "shrunk" / "latissimus_dorsi.webp").write_bytes(b"webp")
    return AtlasService(  # type: ignore[arg-type]
        FakeRepository(),
        MediaResolver(root=tmp_path, url_prefix="/media"),
    )


async def test_exercise_list_is_shaped_for_the_contract(service: AtlasService) -> None:
    response = await service.list_exercises(
        q=None,
        body_parts=(),
        target_categories=(),
        mechanics_tiers=(),
        resistance_sources=(),
        sort="name",
        order="asc",
        page=1,
        per_page=50,
    )

    assert response.total == 1
    assert response.facets.body_part == {"Core": 1}
    # A card grid takes the preview; the detail hero is the one place that loads the original.
    assert response.items[0].image_url == "/media/exercises/shrunk/dragon_flag.webp"
    assert response.items[0].has_engine_vectors is True
    assert response.items[0].created_at.isoformat() == "2026-08-20T10:00:00+00:00"
    assert response.items[0].updated_at.isoformat() == "2026-08-21T10:00:00+00:00"
    assert response.items[0].recommended_rep_profile.high_load is None
    assert response.items[0].recommended_rep_profile.moderate_load is not None
    assert response.items[0].recommended_rep_profile.moderate_load.max == 12
    assert response.items[0].default_load_step_kg == 2.5


async def test_exercise_catalog_returns_all_editor_fields_without_pagination(
    service: AtlasService,
) -> None:
    response = await service.list_exercise_catalog()

    assert response.total == 1
    assert response.items[0].slug == "dragon_flag"
    assert response.items[0].body_part == "Core"
    assert response.items[0].mechanics_tier == "Secondary_Compound"
    assert response.items[0].systemic_propulsive_fcsa_demand == 115
    assert response.items[0].default_load_step_kg == 2.5
    assert response.items[0].recommended_rep_profile.high_load is None
    assert response.items[0].image_url == "/media/exercises/shrunk/dragon_flag.webp"


async def test_muscle_list_takes_the_preview_like_the_exercise_grid(
    service: AtlasService,
) -> None:
    response = await service.list_muscles(
        q=None,
        body_parts=(),
        complexes=(),
        sort="name",
        order="asc",
        page=1,
        per_page=50,
    )

    assert response.items[0].image_url == "/media/muscles/shrunk/latissimus_dorsi.webp"


async def test_related_exercises_put_measured_values_first(service: AtlasService) -> None:
    response = await service.related_exercises(
        muscle_slug="latissimus_dorsi",
        limit=8,
        sort="etu",
    )

    assert [item.relation for item in response.items] == ["measured", "by_target"]
    assert response.items[0].etu_cm2 == 20.0
    assert response.items[0].normalized_etu == 0.5
    assert response.items[1].etu_cm2 is None


async def test_related_exercises_404_for_missing_muscle(service: AtlasService) -> None:
    with pytest.raises(AtlasEntityNotFoundError):
        await service.related_exercises(muscle_slug="missing", limit=8, sort="etu")


async def test_add_exercise_video_deduplicates_youtube_variants(service: AtlasService) -> None:
    response = await service.add_exercise_video(
        slug="barbell_pendlay_row",
        url="https://www.youtube.com/watch?v=1Z-aEpjdphU",
    )

    assert response.video_links == ["https://youtu.be/1Z-aEpjdphU?si=existing"]


async def test_add_exercise_video_appends_new_url(service: AtlasService) -> None:
    response = await service.add_exercise_video(
        slug="barbell_pendlay_row",
        url="https://www.youtube.com/watch?v=YE7VzlLtp-4",
    )

    assert response.video_links[-1] == "https://www.youtube.com/watch?v=YE7VzlLtp-4"
