from uuid import uuid4
from fastapi.testclient import TestClient
from app.api import main as api_main


def test_balance_et_grand_livre_org_inconnue_404():
    client = TestClient(api_main.app)
    org_inconnue = uuid4()
    assert client.get(f"/organisations/{org_inconnue}/balance").status_code == 404
    assert client.get(f"/organisations/{org_inconnue}/grand-livre").status_code == 404


def test_balance_et_grand_livre_coherence_et_filtre_brouillard():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    headers = {"X-Actor-Id": str(api_main._audit_acteur)}
    periode = "2026-09"

    # Nettoyage pour garantir l'idempotence sur la base partagée
    with api_main.pooled_admin_transaction() as _conn_admin, _conn_admin.cursor() as cur:
        cur.execute(
            """
            DELETE FROM lignes_ecriture_comptable
            WHERE organization_id = %s
              AND ecriture_id IN (
                  SELECT id FROM ecritures_comptables
                  WHERE organization_id = %s AND periode = %s
              )
            """,
            (str(org_id), str(org_id), periode),
        )
        cur.execute(
            "DELETE FROM ecritures_comptables WHERE organization_id = %s AND periode = %s",
            (str(org_id), periode),
        )

    # Écriture brouillon (exclue par défaut)
    r_draft = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "OD",
            "periode": periode,
            "date_ecriture": "2026-09-05",
            "libelle": "Brouillon balance",
            "piece_ref": "BAL-DRAFT",
            "lignes": [
                {"compte_pcg": "411000", "debit": "999.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "999.00"},
            ],
        },
    )
    assert r_draft.status_code == 201

    # Écriture validée (incluse)
    r_ok = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": periode,
            "date_ecriture": "2026-09-12",
            "libelle": "Facture balance",
            "piece_ref": "BAL-OK",
            "lignes": [
                {"compte_pcg": "411000", "debit": "400.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "400.00"},
            ],
        },
    )
    assert r_ok.status_code == 201
    ecriture_id = r_ok.json()["id"]
    assert (
        client.post(
            f"/organisations/{org_id}/ecritures/{ecriture_id}/valider",
            headers=headers,
        ).status_code
        == 200
    )

    # Balance sans brouillard
    r_bal = client.get(
        f"/organisations/{org_id}/balance",
        params={"periode": periode},
    )
    assert r_bal.status_code == 200
    bal = r_bal.json()
    assert bal["equilibre"] is True
    assert bal["total_debit"] == "400.00"
    assert bal["total_credit"] == "400.00"

    # Grand livre filtré sur 411000
    r_gl = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "compte_pcg": "411000"},
    )
    assert r_gl.status_code == 200
    gl = r_gl.json()
    assert len(gl["comptes"]) == 1
    assert gl["comptes"][0]["solde_final"] == "400.00"
