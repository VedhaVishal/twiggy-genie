from fastapi.testclient import TestClient

from app import models
from app.main import app


def test_health():
    r = TestClient(app).get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_dataset_allergen_vocabulary_is_frozen():
    assert models.CANONICAL_ALLERGENS == (
        "dairy",
        "gluten",
        "soy",
        "peanut",
        "tree_nut",
        "egg",
        "shellfish",
    )
