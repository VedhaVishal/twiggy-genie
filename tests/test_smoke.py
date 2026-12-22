import pytest
from fastapi.testclient import TestClient

from app import models
from app.config import settings
from app.main import app


@pytest.mark.skipif(not settings.database_url, reason="needs DATABASE_URL (health runs SELECT 1)")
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
