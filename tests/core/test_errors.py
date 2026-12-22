from app.errors import TwiggyError


def test_internal_is_500_and_business_refusals_default_to_409():
    assert TwiggyError("INTERNAL", "x").http_status == 500
    assert TwiggyError("ALLERGEN_VIOLATION", "x").http_status == 409


def test_unhandled_exception_is_internal_envelope_without_details():
    from fastapi.testclient import TestClient

    from app.main import app

    async def boom():
        raise RuntimeError("secret detail postgresql://user:pw@host")

    app.add_api_route("/api/_test_boom", boom)
    # first, ahead of the /api/{rest:path} guard that mount_frontend registers last
    app.router.routes.insert(0, app.router.routes.pop())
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
