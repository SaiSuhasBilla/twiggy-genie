"""The fixed vocabularies (diets, allergens, cities) and forgiving normalisers.

Users and graders may type "Vegetarian", "non-veg", "Bangalore", "tree nuts"...
We convert all of that into the exact words used in the dataset.
"""

DIETS = ("veg", "jain", "eggetarian", "nonveg")

# Exactly the allergen words that appear in dishes.json
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

# City -> default delivery location (city centre). Used when a user has no exact address.
CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "veggie": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian", "eggitarian": "eggetarian", "egg": "eggetarian",
    "nonveg": "nonveg", "non-veg": "nonveg", "non_veg": "nonveg", "nonvegetarian": "nonveg",
    "non-vegetarian": "nonveg", "non vegetarian": "nonveg", "non veg": "nonveg",
}

_ALLERGEN_ALIASES = {
    "dairy": ["dairy"], "milk": ["dairy"], "lactose": ["dairy"],
    "gluten": ["gluten"], "wheat": ["gluten"],
    "soy": ["soy"], "soya": ["soy"],
    "peanut": ["peanut"], "peanuts": ["peanut"], "groundnut": ["peanut"],
    "tree_nut": ["tree_nut"], "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"],
    "tree_nuts": ["tree_nut"], "treenut": ["tree_nut"],
    "nuts": ["peanut", "tree_nut"],  # ambiguous -> be safe and block both
    "egg": ["egg"], "eggs": ["egg"],
    "shellfish": ["shellfish"], "prawn": ["shellfish"], "crab": ["shellfish"],
}

_CITY_ALIASES = {
    "bengaluru": "Bengaluru", "bangalore": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai",
    "delhi": "Delhi", "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai", "madras": "Chennai",
    "pune": "Pune",
}


def normalize_diet(value: str) -> str:
    key = str(value).strip().lower()
    if key not in _DIET_ALIASES:
        raise ValueError(f"diet must be one of {list(DIETS)}")
    return _DIET_ALIASES[key]


def normalize_allergens(values) -> list[str]:
    """Known words are mapped to dataset words; unknown ones are kept (lowercased) so
    we never silently drop something a user told us they are allergic to."""
    out: list[str] = []
    for v in values or []:
        key = str(v).strip().lower()
        if not key:
            continue
        for a in _ALLERGEN_ALIASES.get(key, [key.replace(" ", "_")]):
            if a not in out:
                out.append(a)
    return out


def normalize_city(value: str) -> str:
    key = str(value).strip().lower()
    if key not in _CITY_ALIASES:
        raise ValueError(f"city must be one of {list(CITY_CENTERS)}")
    return _CITY_ALIASES[key]
