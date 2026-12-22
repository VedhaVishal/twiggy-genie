"""geo.py (D16). Expected values are worked out by hand in the comments."""

import math

import pytest

from app.geo import EARTH_RADIUS_KM, eta_minutes, haversine_km

# One degree of arc on a 6371 km sphere: 6371 * pi / 180 = 111.1949 km
ONE_DEGREE_KM = EARTH_RADIUS_KM * math.pi / 180


def test_same_point_is_zero():
    assert haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == 0.0


def test_one_degree_of_latitude():
    # Along a meridian the distance is exactly the arc: 111.19 km, at any longitude.
    assert haversine_km(12.0, 77.0, 13.0, 77.0) == pytest.approx(ONE_DEGREE_KM, rel=1e-9)
    assert ONE_DEGREE_KM == pytest.approx(111.1949, abs=1e-4)


def test_one_degree_of_longitude_on_equator():
    assert haversine_km(0.0, 0.0, 0.0, 1.0) == pytest.approx(ONE_DEGREE_KM, rel=1e-9)


def test_longitude_shrinks_with_latitude():
    # At 60° N a degree of longitude is about cos(60°) = half as long: ~55.6 km
    # (slightly more than half, because the great circle cuts inside the parallel).
    d = haversine_km(60.0, 0.0, 60.0, 1.0)
    assert d == pytest.approx(55.6, abs=0.05)


def test_symmetric():
    a = haversine_km(12.9716, 77.5946, 12.9352, 77.6245)
    b = haversine_km(12.9352, 77.6245, 12.9716, 77.5946)
    assert a == b


def test_bengaluru_mg_road_to_koramangala():
    # dlat = 0.0364° -> 4.047 km; dlng = 0.0299° * cos(12.95°) -> 3.240 km;
    # sqrt(4.047² + 3.240²) = 5.18 km (flat-earth is accurate at this scale).
    assert haversine_km(12.9716, 77.5946, 12.9352, 77.6245) == pytest.approx(5.18, abs=0.01)


def test_antipodes_is_half_the_circumference():
    assert haversine_km(0.0, 0.0, 0.0, 180.0) == pytest.approx(math.pi * EARTH_RADIUS_KM)


@pytest.mark.parametrize(
    ("prep", "km", "expected"),
    [
        (20, 0.0, 25),  # 20 + 5 pickup + 0 travel
        (20, 4.0, 37),  # 4 km at 20 km/h = 12 min -> 20 + 5 + 12
        (15, 3.0, 29),  # 3 km = exactly 9 min: a whole number is not bumped up
        (20, 3.1, 35),  # 3.1 km = 9.3 min -> 34.3, rounded up
        (10, 8.0, 39),  # edge of the 8 km radius: 24 min travel
        (0, 0.01, 6),  # 0.03 min travel still rounds up to a whole minute
    ],
)
def test_eta_minutes(prep, km, expected):
    assert eta_minutes(prep, km) == expected


def test_eta_rejects_negative_inputs():
    with pytest.raises(ValueError):
        eta_minutes(-1, 1.0)
    with pytest.raises(ValueError):
        eta_minutes(10, -0.5)
