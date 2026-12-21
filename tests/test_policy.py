"""The guardrail rules, tested directly (no web server, no database)."""
from types import SimpleNamespace as Dish

import pytest

from app import policy, vocab


def dish(veg_type="veg", jain=False, allergens=()):
    return Dish(veg_type=veg_type, jain_friendly=jain, allergens=list(allergens))


@pytest.mark.parametrize(
    "diet, veg_type, jain, ok",
    [
        ("nonveg", "nonveg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "veg", False, True),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),      # eggs are not vegetarian here
        ("veg", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),     # veg but not marked jain-friendly
        ("jain", "egg", True, False),
        ("jain", "nonveg", False, False),
    ],
)
def test_diet_matrix(diet, veg_type, jain, ok):
    assert (policy.diet_violation(veg_type, jain, diet) is None) is ok


def test_unknown_diet_is_refused_not_guessed():
    assert policy.diet_violation("veg", False, "keto") is not None


def test_allergen_detected():
    assert policy.allergen_violations(["gluten", "peanut"], ["peanut"]) == ["allergen:peanut"]
    assert policy.allergen_violations(["gluten"], ["peanut", "soy"]) == []
    assert policy.allergen_violations([], ["peanut"]) == []


def test_nonveg_user_with_egg_allergy_is_still_protected():
    """Chicken Kathi Roll is 'nonveg' but contains egg: a diet check alone would miss it."""
    kathi = dish("nonveg", allergens=["gluten", "egg"])
    assert policy.dish_violations(kathi, "nonveg", ["egg"]) == ["allergen:egg"]


def test_multiple_reasons_reported():
    d = dish("nonveg", allergens=["shellfish"])
    assert policy.dish_violations(d, "veg", ["shellfish"]) == ["diet:veg", "allergen:shellfish"]


def test_vocab_normalisers():
    assert vocab.normalize_diet("Vegetarian") == "veg"
    assert vocab.normalize_diet("non-veg") == "nonveg"
    assert vocab.normalize_city("Bangalore") == "Bengaluru"
    assert vocab.normalize_allergens(["Tree Nuts", "peanut", "peanuts"]) == ["tree_nut", "peanut"]
    assert vocab.normalize_allergens(["nuts"]) == ["peanut", "tree_nut"]   # ambiguous -> block both
    assert vocab.normalize_allergens(["sesame"]) == ["sesame"]             # unknown kept, never dropped
    with pytest.raises(ValueError):
        vocab.normalize_diet("carnivore")
    with pytest.raises(ValueError):
        vocab.normalize_city("Atlantis")
