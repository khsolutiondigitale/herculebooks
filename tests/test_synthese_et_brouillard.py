from fastapi.testclient import TestClient
from app.api import main as api_main


def test_inclure_brouillard_balance_grand_livre_et_synthese():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    headers = {"X-Actor-Id": str(api_main._audit_acteur)}
    periode = "2026-08"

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

    # 1. Écriture validée : 1000.00 client (411000) / prestation (706000)
    r_ok = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": periode,
            "date_ecriture": "2026-08-10",
            "libelle": "Prestation validée",
            "piece_ref": "SYN-OK",
            "lignes": [
                {"compte_pcg": "411000", "debit": "1000.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "1000.00"},
            ],
        },
    )
    assert r_ok.status_code == 201
    assert (
        client.post(
            f"/organisations/{org_id}/ecritures/{r_ok.json()['id']}/valider",
            headers=headers,
        ).status_code
        == 200
    )

    # 2. Écriture brouillon : 250.00 charge (606000) / fournisseur (401000)
    r_draft = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "AC",
            "periode": periode,
            "date_ecriture": "2026-08-18",
            "libelle": "Charge brouillon",
            "piece_ref": "SYN-DRAFT",
            "lignes": [
                {"compte_pcg": "606000", "debit": "250.00", "credit": "0.00"},
                {"compte_pcg": "401000", "debit": "0.00", "credit": "250.00"},
            ],
        },
    )
    assert r_draft.status_code == 201

    # Sans brouillard
    bal_off = client.get(
        f"/organisations/{org_id}/balance",
        params={"periode": periode, "inclure_brouillard": "false"},
    ).json()
    assert bal_off["total_debit"] == "1000.00"

    # Avec brouillard sur /balance, /grand-livre et /synthese
    bal_on = client.get(
        f"/organisations/{org_id}/balance",
        params={"periode": periode, "inclure_brouillard": "true"},
    ).json()
    assert bal_on["total_debit"] == "1250.00"
    assert bal_on["equilibre"] is True

    gl_on = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "compte_pcg": "606000", "inclure_brouillard": "true"},
    ).json()
    assert len(gl_on["comptes"]) == 1
    assert gl_on["comptes"][0]["solde_final"] == "250.00"

    syn_off = client.get(
        f"/organisations/{org_id}/synthese",
        params={"periode": periode, "inclure_brouillard": "false"},
    ).json()
    assert syn_off["compte_de_resultat"]["resultat_net"] == "1000.00"

    syn_on = client.get(
        f"/organisations/{org_id}/synthese",
        params={"periode": periode, "inclure_brouillard": "true"},
    ).json()
    assert syn_on["compte_de_resultat"]["charges"] == "250.00"
    assert syn_on["compte_de_resultat"]["produits"] == "1000.00"
    assert syn_on["compte_de_resultat"]["resultat_net"] == "750.00"
    assert syn_on["compte_de_resultat"]["type_resultat"] == "BENEFICE"
