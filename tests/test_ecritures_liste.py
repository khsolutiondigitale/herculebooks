from uuid import uuid4
from fastapi.testclient import TestClient
from app.api import main as api_main


def test_lister_ecritures_org_inconnue_404():
    client = TestClient(api_main.app)
    resp = client.get(f"/organisations/{uuid4()}/ecritures")
    assert resp.status_code == 404


def test_lister_ecritures_filtres_statut_et_periode():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    resp = client.get(
        f"/organisations/{org_id}/ecritures",
        params={"periode": "2026-12", "journal_code": "VE", "statut": "VALIDEE"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] >= 1
    assert all(item["statut"] == "VALIDEE" for item in data["items"])
