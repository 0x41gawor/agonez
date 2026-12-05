from pathlib import Path

import pytest

from agonez_api.core.media import MediaResolver


def test_media_resolver_returns_existing_slug_asset(tmp_path: Path) -> None:
    exercise_dir = tmp_path / "exercises"
    exercise_dir.mkdir()
    (exercise_dir / "dragon_flag.png").write_bytes(b"png")
    resolver = MediaResolver(root=tmp_path, url_prefix="/media")

    assert resolver.image_url("exercises", "dragon_flag") == (
        "/media/exercises/dragon_flag.png"
    )
    assert resolver.image_url("exercises", "not_installed") is None


def test_media_resolver_prefers_modern_extensions_and_builds_gallery(tmp_path: Path) -> None:
    muscle_dir = tmp_path / "muscles"
    gallery_dir = tmp_path / "galleries" / "muscles" / "latissimus_dorsi"
    muscle_dir.mkdir()
    gallery_dir.mkdir(parents=True)
    (muscle_dir / "latissimus_dorsi.png").write_bytes(b"png")
    (muscle_dir / "latissimus_dorsi.webp").write_bytes(b"webp")
    (gallery_dir / "02-insertion.jpg").write_bytes(b"jpg")
    (gallery_dir / "01-origin.webp").write_bytes(b"webp")
    (gallery_dir / "notes.txt").write_text("ignored")
    resolver = MediaResolver(
        root=tmp_path,
        url_prefix="/media",
        public_base_url="https://cdn.example/agonez/",
    )

    assert resolver.image_url("muscles", "latissimus_dorsi") == (
        "https://cdn.example/agonez/muscles/latissimus_dorsi.webp"
    )
    assert resolver.gallery_urls("muscles", "latissimus_dorsi") == [
        "https://cdn.example/agonez/galleries/muscles/latissimus_dorsi/01-origin.webp",
        "https://cdn.example/agonez/galleries/muscles/latissimus_dorsi/02-insertion.jpg",
    ]


def test_media_resolver_rejects_path_traversal(tmp_path: Path) -> None:
    resolver = MediaResolver(root=tmp_path, url_prefix="/media")
    with pytest.raises(ValueError, match="Invalid media slug"):
        resolver.image_url("exercises", "../secret")


def test_media_resolver_prefers_the_generated_preview(tmp_path: Path) -> None:
    exercise_dir = tmp_path / "exercises"
    (exercise_dir / "shrunk").mkdir(parents=True)
    (exercise_dir / "dragon_flag.png").write_bytes(b"png")
    (exercise_dir / "shrunk" / "dragon_flag.webp").write_bytes(b"webp")
    (exercise_dir / "front_lever.png").write_bytes(b"png")
    resolver = MediaResolver(root=tmp_path, url_prefix="/media")

    assert resolver.preview_url("exercises", "dragon_flag") == (
        "/media/exercises/shrunk/dragon_flag.webp"
    )
    # A slug the last generator run did not cover still gets its original.
    assert resolver.preview_url("exercises", "front_lever") == (
        "/media/exercises/front_lever.png"
    )
    assert resolver.preview_url("exercises", "not_installed") is None
    # The full image is untouched: detail views still want the original.
    assert resolver.image_url("exercises", "dragon_flag") == "/media/exercises/dragon_flag.png"


def test_media_resolver_previews_muscles_too(tmp_path: Path) -> None:
    muscle_dir = tmp_path / "muscles"
    (muscle_dir / "shrunk").mkdir(parents=True)
    (muscle_dir / "latissimus_dorsi.png").write_bytes(b"png")
    (muscle_dir / "shrunk" / "latissimus_dorsi.webp").write_bytes(b"webp")
    resolver = MediaResolver(root=tmp_path, url_prefix="/media")

    assert resolver.preview_url("muscles", "latissimus_dorsi") == (
        "/media/muscles/shrunk/latissimus_dorsi.webp"
    )
    assert resolver.image_url("muscles", "latissimus_dorsi") == (
        "/media/muscles/latissimus_dorsi.png"
    )


def test_media_resolver_rejects_path_traversal_in_previews(tmp_path: Path) -> None:
    resolver = MediaResolver(root=tmp_path, url_prefix="/media")
    with pytest.raises(ValueError, match="Invalid media slug"):
        resolver.preview_url("exercises", "../secret")
