from app.errors import TwiggyError


def test_internal_is_500_and_business_refusals_default_to_409():
    assert TwiggyError("INTERNAL", "x").http_status == 500
    assert TwiggyError("ALLERGEN_VIOLATION", "x").http_status == 409


def test_unhandled_exception_is_internal_envelope_without_details():
    from fastapi.testclient import TestClient

    from app.main import app

    @app.get("/api/_test_boom")
    async def boom():
        raise RuntimeError("secret detail postgresql://user:pw@host")

    try:
        r = TestClient(app, raise_server_exceptions=False).get("/api/_test_boom")
    finally:
        app.router.routes = [
            rt for rt in app.router.routes if getattr(rt, "path", None) != "/api/_test_boom"
        ]
    assert r.status_code == 500
    assert r.json() == {
        "error": {"code": "INTERNAL", "message": "Something went wrong on our side.", "details": {}}
    }
    assert "secret" not in r.text
