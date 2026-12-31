from fastapi.testclient import TestClient
from app.api import main as api_main


def test_export_csv_grand_livre():
    client = TestClient(api_main.app)
    org_id = api_main._org_demo.id
    headers = {"X-Actor-Id": str(api_main._audit_acteur)}
    periode = "2026-06"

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
            "date_ecriture": "2026-06-20",
            "libelle": "Facture GL CSV",
            "piece_ref": "GLCSV-01",
            "lignes": [
                {"compte_pcg": "411000", "debit": "850.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "850.00"},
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

    resp = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "compte_pcg": "411000", "format": "csv"},
    )
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "GRAND_LIVRE_" in resp.headers["content-disposition"]
    body = resp.content.decode("utf-8-sig")
    assert "ComptePCG;DateEcriture;Periode;Journal;PieceRef;Statut;Libelle;Debit;Credit;SoldeCumule" in body
    assert "411000;2026-06-20;2026-06;VE;GLCSV-01;VALIDEE;Facture GL CSV;850,00;0,00;850,00" in body
