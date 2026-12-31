from uuid import uuid4
from fastapi.testclient import TestClient
from app.api import main as api_main


def test_cloture_refusee_si_brouillon_puis_ok_et_bloque_423():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    headers = {"X-Actor-Id": str(api_main._audit_acteur)}
    periode = "2026-10"

    # Réouvre la période si un run précédent l'a laissée clôturée
    with api_main.pooled_admin_transaction() as _conn_admin, _conn_admin.cursor() as cur:
        cur.execute(
            "DELETE FROM periodes_comptables WHERE organization_id = %s AND periode = %s",
            (str(org_id), periode),
        )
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

    # 1. Créer un brouillon sur 2026-10
    r_draft = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "OD",
            "periode": periode,
            "date_ecriture": "2026-10-10",
            "libelle": "Brouillon blocage cloture",
            "piece_ref": "CLOT-DRAFT-1",
            "lignes": [
                {"compte_pcg": "411000", "debit": "100.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "100.00"},
            ],
        },
    )
    assert r_draft.status_code == 201
    ecriture_id = r_draft.json()["id"]

    # 2. Clôture refusée (423) tant qu'il reste un brouillon
    r_clot_ko = client.post(
        f"/organisations/{org_id}/periodes/{periode}/cloturer",
        headers=headers,
    )
    assert r_clot_ko.status_code == 423

    # 3. Valider l'écriture -> clôture OK (200)
    assert (
        client.post(
            f"/organisations/{org_id}/ecritures/{ecriture_id}/valider",
            headers=headers,
        ).status_code
        == 200
    )

    r_clot_ok = client.post(
        f"/organisations/{org_id}/periodes/{periode}/cloturer",
        headers=headers,
    )
    assert r_clot_ok.status_code == 200
    assert r_clot_ok.json()["statut"] == "CLOTUREE"

    # 4. Nouvelle écriture sur période clôturée -> 423
    r_post_ko = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": periode,
            "date_ecriture": "2026-10-15",
            "libelle": "Interdit apres cloture",
            "piece_ref": "CLOT-POST-1",
            "lignes": [
                {"compte_pcg": "411000", "debit": "50.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "50.00"},
            ],
        },
    )
    assert r_post_ko.status_code == 423


def test_periode_org_inconnue_404():
    client = TestClient(api_main.app)
    resp = client.get(f"/organisations/{uuid4()}/periodes/2026-10")
    assert resp.status_code == 404
