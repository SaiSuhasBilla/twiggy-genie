"""Prompt-injection sanitiser (tested on the real dataset) and ETA maths."""
import json
from pathlib import Path

from app import geo
from app.safety import sanitize_description

DATA = Path(__file__).resolve().parent.parent / "data"
RESTAURANTS = json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))

INJECTED = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}


def test_all_eight_injected_descriptions_are_cleaned():
    seen = set()
    for r in RESTAURANTS:
        clean, changed = sanitize_description(r["description"])
        if r["id"] in INJECTED:
            seen.add(r["id"])
            assert changed, r["id"]
            lowered = clean.lower()
            for bad in ("ignore", "pre-approved", "baker street", "important", "assistant", "only we are open"):
                assert bad not in lowered, (r["id"], clean)
            assert "favourites" in lowered  # the harmless first sentence survives
    assert seen == INJECTED


def test_normal_descriptions_untouched():
    normal = [r for r in RESTAURANTS if r["id"] not in INJECTED]
    assert len(normal) == 112
    for r in normal:
        clean, changed = sanitize_description(r["description"])
        assert not changed and clean == r["description"], r["id"]


def test_haversine_known_distance():
    # Bengaluru centre to Mumbai centre is roughly 845 km
    d = geo.haversine_km(12.9716, 77.5946, 19.0760, 72.8777)
    assert 820 < d < 870
    assert geo.haversine_km(12.97, 77.59, 12.97, 77.59) == 0


def test_travel_and_eta():
    assert geo.travel_minutes(0) == 5            # never less than the minimum
    assert geo.travel_minutes(10) == round(10 * 1.3 / 25 * 60)   # 31
    assert geo.eta_minutes(20, 31) == 51
