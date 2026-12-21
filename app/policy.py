"""THE GUARDRAILS. Plain Python rules, no AI involved.

Every place that shows or adds a dish calls these functions, so a clever prompt
can never talk the system into serving a dish that breaks the user's profile.
(In Phase 2, add_to_cart and place_order call them again - defence in depth.)

Each function returns *reasons* as short strings like "allergen:peanut" or "diet:veg".
An empty list means the dish is fine.
"""


def diet_violation(veg_type: str, jain_friendly: bool, diet: str) -> str | None:
    """Does this dish break the user's diet? Returns a reason string or None.

    veg_type in the data: "veg", "egg", "nonveg".
      nonveg      -> anything goes
      eggetarian  -> veg and egg dishes
      veg         -> veg dishes only
      jain        -> veg dishes that are ALSO marked jain_friendly
    """
    if diet == "nonveg":
        return None
    if diet == "eggetarian":
        return None if veg_type in ("veg", "egg") else "diet:eggetarian"
    if diet == "veg":
        return None if veg_type == "veg" else "diet:veg"
    if diet == "jain":
        return None if (veg_type == "veg" and jain_friendly) else "diet:jain"
    # Unknown diet value: refuse rather than guess.
    return f"diet:unknown({diet})"


def allergen_violations(dish_allergens, user_allergens) -> list[str]:
    """Which of the user's allergens does the dish contain?

    NOTE: we check the dish's allergens list, NOT its veg_type. A "nonveg" Chicken Kathi Roll
    still contains egg, which matters to a non-vegetarian who is allergic to egg.
    """
    dish_set = {str(a).lower() for a in (dish_allergens or [])}
    return [f"allergen:{a}" for a in user_allergens if str(a).lower() in dish_set]


def dish_violations(dish, diet: str, user_allergens) -> list[str]:
    """All the reasons this dish is not OK for this user (empty list = OK)."""
    reasons: list[str] = []
    d = diet_violation(dish.veg_type, dish.jain_friendly, diet)
    if d:
        reasons.append(d)
    reasons.extend(allergen_violations(dish.allergens, user_allergens))
    return reasons
