"""Distance and ETA (D16). Owner: core. Pure functions."""


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    raise NotImplementedError


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    """prep + pickup buffer + travel at rider speed, rounded up."""
    raise NotImplementedError
