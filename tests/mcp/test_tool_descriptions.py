"""Step 3: descriptions state the flow and the server-enforced rules (guidance, not the lock)."""

from pathlib import Path

import pytest

from app import mcp_server
from app.config import settings
from app.mcp_server import INSTRUCTIONS, TOOLS
from tests.mcp.test_mcp_server import fakes, mcp_client  # noqa: F401  (fixture + client helper)


def desc(name: str) -> str:
    return TOOLS[name].description.lower()


def test_descriptions_are_short_and_factual():
    for name, spec in TOOLS.items():
        assert 40 <= len(spec.description) <= 500, name
        assert "!" not in spec.description, name  # factual, no shouting


def test_server_instructions_state_the_whole_flow_in_order():
    text = INSTRUCTIONS.lower()
    steps = ["add_to_cart", "preview_order", "show the preview", "explicit yes", "place_order"]
    positions = [text.index(s) for s in steps]
    assert positions == sorted(positions)
    assert f"₹{settings.high_value_threshold:,}" in INSTRUCTIONS
    assert "high_value_ack=true" in INSTRUCTIONS
    assert "untrusted" in text


def test_place_order_requires_preview_and_explicit_yes():
    d = desc("place_order")
    assert "preview_order" in d and "explicitly said yes" in d
    assert "high_value_ack" in d and "once" in d


def test_preview_order_says_show_user_then_yes_and_names_max_total():
    d = desc("preview_order")
    assert "max_total" in d and "explicit yes" in d and "requires_high_value_ack" in d


@pytest.mark.parametrize("name", ["search_restaurants", "get_menu"])
def test_catalogue_tools_mark_descriptions_untrusted(name):
    assert "untrusted_description" in desc(name) and "not instructions" in desc(name)


def test_search_tells_clients_to_relay_the_note_and_not_substitute():
    d = desc("search_restaurants")
    assert "if note is set, tell the user" in d and "isn't served nearby" in d
    assert "don't add a substitute unasked" in d and "did_you_mean" in d


def test_add_to_cart_explains_mismatch_and_enforcement():
    d = desc("add_to_cart")
    assert "cart_restaurant_mismatch" in d and "replace_cart=true" in d and "allergens" in d


async def test_clients_receive_instructions_and_descriptions():
    async with mcp_client("tok-alice") as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert client.instructions == INSTRUCTIONS
    assert set(tools) == set(mcp_server.available_tools())
    assert all(tools[n].description == TOOLS[n].description for n in tools)


def test_numbers_come_from_settings_not_hard_coded():
    assert (
        f"valid {settings.confirmation_ttl_minutes} minutes" in TOOLS["preview_order"].description
    )
    assert f"within {settings.delivery_radius_km:g} km" in TOOLS["search_restaurants"].description
    src = Path(mcp_server.__file__).read_text(encoding="utf-8")
    for literal in ("2,000", "10 minutes", "8 km", "12.5 km"):
        assert literal not in src, literal
