from uuid import uuid4
from fastapi.testclient import TestClient
from app.api import main as api_main


def test_fec_organisation_inconnue_retourne_404():
    client = TestClient(api_main.app)
    resp = client.get(f"/organisations/{uuid4()}/fec")
    assert resp.status_code == 404


def test_fec_periode_invalide_retourne_422():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    resp = client.get(f"/organisations/{org_id}/fec", params={"periode": "202612"})
    assert resp.status_code == 422


def test_fec_exclut_brouillard_et_inclut_validee():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    actor = str(api_main._audit_acteur)
    headers = {"X-Actor-Id": actor}

    # 1. Écriture brouillon (doit être exclue du FEC)
    r_draft = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "OD",
            "periode": "2026-11",
            "date_ecriture": "2026-11-15",
            "libelle": "Brouillon exclu FEC",
            "piece_ref": "DRAFT-FEC-1",
            "lignes": [
                {"compte_pcg": "411000", "debit": "500.00", "credit": "0.00", "libelle_ligne": "Draft D"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "500.00", "libelle_ligne": "Draft C"},
            ],
        },
    )
    assert r_draft.status_code == 201

    # 2. Écriture validée (doit apparaître dans le FEC)
    r_ok = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": "2026-11",
            "date_ecriture": "2026-11-20",
            "libelle": "Vente FEC",
            "piece_ref": "FEC-2026-11",
            "lignes": [
                {"compte_pcg": "411000", "debit": "300.00", "credit": "0.00", "libelle_ligne": "Client FEC"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "300.00", "libelle_ligne": "Presta FEC"},
            ],
        },
    )
    assert r_ok.status_code == 201
    ecriture_id = r_ok.json()["id"]

    r_val = client.post(f"/organisations/{org_id}/ecritures/{ecriture_id}/valider", headers=headers)
    assert r_val.status_code == 200

    # 3. Export filtré sur 2026-11
    resp = client.get(f"/organisations/{org_id}/fec", params={"periode": "2026-11"})
    assert resp.status_code == 200
    body = resp.text
    assert "Draft D" not in body
    assert "Client FEC" in body
    assert resp.headers["x-fec-equilibre"] == "true"
    assert resp.headers["x-fec-total-debit"] == resp.headers["x-fec-total-credit"]
