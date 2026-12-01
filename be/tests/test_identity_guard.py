"""T-INT-ID-08: no positional track identity is left in ``modules/`` (T3.1; ``02`` §3.4, D5).

Tracks are found by lineage keys. ``logical_key`` is a label that run creation still writes
(``day:N`` / ``slot:N``) and Apply will write (the lineage UUID); no code may read it back.
"""

import re
from pathlib import Path

MODULES = Path(__file__).resolve().parents[1] / "src" / "agonez_api" / "modules"

FORBIDDEN = {
    "the removed ordinal parser": re.compile(r"_logical_ordinal"),
    "SQL that builds a positional key": re.compile(r"'(?:slot|day):'\s*\|\|"),
    "Python that parses a positional key": re.compile(r"logical_key\b[^\n]*\.split\("),
    "a read of logical_key in Python": re.compile(r"\[\s*[\"'](?:workout_)?logical_key[\"']\s*\]"),
    "a read of logical_key in SQL": re.compile(r"\w\.logical_key\b|logical_key\s*(?:=|<>|AS)"),
}


def violations(text: str) -> list[str]:
    return [
        f"{line_no}: {name}: {line.strip()}"
        for line_no, line in enumerate(text.splitlines(), start=1)
        for name, pattern in FORBIDDEN.items()
        if pattern.search(line)
    ]


def test_int_id_08_no_positional_identity_in_modules() -> None:
    files = sorted(MODULES.rglob("*.py"))
    assert files
    found = {
        str(path.relative_to(MODULES)): hits
        for path in files
        if (hits := violations(path.read_text("utf-8")))
    }
    assert found == {}


def test_int_id_08_the_guard_sees_each_form() -> None:
    planted = [
        "slot_ordinal = self._logical_ordinal(track['logical_key'], 'slot')",
        "AND track.logical_key = 'slot:' || slot.ordinal::text",
        "prefix, value = logical_key.split(':', 1)",
        "track.name AS workout_name, track.logical_key AS workout_logical_key,",
        'self._ordinal(item["logical_key"])',
        "'day:' || day.ordinal",
    ]
    assert all(violations(line) for line in planted)
    # Writing the label at run creation stays allowed.
    assert not violations("plan_run_id, logical_key, plan_lineage_key, name, description")
