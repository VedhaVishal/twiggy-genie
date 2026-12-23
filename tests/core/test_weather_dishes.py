"""D78: the weather reorders dishes; it never hides one."""

from app import models as m
from app.meals import _LIGHT, _WARM, MEALS, suits_weather
from app.suggest import weather_mood


def test_mood_from_the_weather():
    def mood(temp, raining=False):
        return weather_mood(m.Weather(temp_c=temp, raining=raining, code=0))

    assert mood(30, raining=True) == "warm"
    assert mood(18) == "warm"
    assert mood(36) == "light"
    assert mood(27) is None
    assert weather_mood(None) is None


def test_dishes_that_suit_it():
    assert suits_weather("Mutton Biryani (Large)", "warm")
    assert not suits_weather("Mutton Biryani", "light")
    assert suits_weather("Quinoa Salad", "light")
    assert not suits_weather("Quinoa Salad", None)


def test_the_tables_only_name_known_dishes():
    assert (_WARM | _LIGHT) <= set(MEALS)
