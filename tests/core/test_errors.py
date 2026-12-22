from app.errors import TwiggyError


def test_internal_is_500_and_business_refusals_default_to_409():
    assert TwiggyError("INTERNAL", "x").http_status == 500
    assert TwiggyError("ALLERGEN_VIOLATION", "x").http_status == 409
