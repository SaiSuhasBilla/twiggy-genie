"""Distance and delivery-time maths."""
from math import asin, cos, radians, sin, sqrt

from app.config import AVG_SPEED_KMPH, MIN_TRAVEL_MINUTES, ROAD_FACTOR


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Straight-line distance between two lat/lng points in kilometres."""
    lat1, lng1, lat2, lng2 = map(radians, (lat1, lng1, lat2, lng2))
    a = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lng2 - lng1) / 2) ** 2
    return 2 * 6371.0 * asin(sqrt(a))


def travel_minutes(distance_km: float) -> int:
    """Rider travel time. Roads are longer than straight lines, so multiply by ROAD_FACTOR."""
    minutes = distance_km * ROAD_FACTOR / AVG_SPEED_KMPH * 60
    return max(MIN_TRAVEL_MINUTES, round(minutes))


def eta_minutes(prep_minutes: int, travel_min: int) -> int:
    """Delivery ETA = kitchen prep time + travel time."""
    return int(prep_minutes) + int(travel_min)
