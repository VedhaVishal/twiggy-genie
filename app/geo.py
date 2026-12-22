"""Distance and ETA (D16). Owner: core. Pure functions."""

import math

from app.config import settings

EARTH_RADIUS_KM = 6371.0  # mean radius; within 0.5 % of the ellipsoid at India's latitudes


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in km between two (lat, lng) points given in degrees."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    # min(1.0, ...) guards asin against a float a hair above 1 for near-antipodal points
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, a)))


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    """prep + pickup buffer + travel at rider speed, rounded up."""
    if prep_minutes < 0 or distance_km < 0:
        raise ValueError("prep_minutes and distance_km must be non-negative")
    travel = distance_km / settings.rider_kmph * 60
    # Round up, never down: promising 37 min and arriving at 37.4 is a broken promise.
    return math.ceil(prep_minutes + settings.pickup_buffer_minutes + travel)
