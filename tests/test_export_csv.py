from fastapi.testclient import TestClient
from app.api import main as api_main


def test_export_csv_balance_et_synthese():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    headers = {"X-Actor-Id": str(api_main._audit_acteur)}
    periode = "2026-07"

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

    r_ok = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": periode,
            "date_ecriture": "2026-07-15",
            "libelle": "Vente export CSV",
            "piece_ref": "CSV-01",
            "lignes": [
                {"compte_pcg": "411000", "debit": "600.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "600.00"},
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

    # Export CSV Balance
    r_bal = client.get(
        f"/organisations/{org_id}/balance",
        params={"periode": periode, "format": "csv"},
    )
    assert r_bal.status_code == 200
    assert "text/csv" in r_bal.headers["content-type"]
    assert "BALANCE_" in r_bal.headers["content-disposition"]
    body_bal = r_bal.content.decode("utf-8-sig")
    assert "ComptePCG;TotalDebit;TotalCredit;SoldeDebiteur;SoldeCrediteur" in body_bal
    assert "TOTAL;600,00;600,00;600,00;600,00" in body_bal

    # Export CSV Synthèse
    r_syn = client.get(
        f"/organisations/{org_id}/synthese",
        params={"periode": periode, "format": "csv"},
    )
    assert r_syn.status_code == 200
    assert "text/csv" in r_syn.headers["content-type"]
    assert "SYNTHESE_" in r_syn.headers["content-disposition"]
    body_syn = r_syn.content.decode("utf-8-sig")
    assert "Section;Rubrique;Montant;Detail" in body_syn
    assert "COMPTE_DE_RESULTAT;Resultat Net;600,00;BENEFICE" in body_syn

    # Format invalide -> 422
    r_bad = client.get(
        f"/organisations/{org_id}/balance",
        params={"periode": periode, "format": "xlsx"},
    )
    assert r_bad.status_code == 422
