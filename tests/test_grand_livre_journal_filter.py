from fastapi.testclient import TestClient
from app.api import main as api_main


def test_grand_livre_filtre_journal_json_et_csv():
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

    r_ve = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "VE",
            "periode": periode,
            "date_ecriture": "2026-08-10",
            "libelle": "Vente filtre VE",
            "piece_ref": "VE-801",
            "lignes": [
                {"compte_pcg": "411000", "debit": "1200.00", "credit": "0.00"},
                {"compte_pcg": "706000", "debit": "0.00", "credit": "1200.00"},
            ],
        },
    )
    assert r_ve.status_code == 201
    assert (
        client.post(
            f"/organisations/{org_id}/ecritures/{r_ve.json()['id']}/valider",
            headers=headers,
        ).status_code
        == 200
    )

    r_ac = client.post(
        f"/organisations/{org_id}/ecritures",
        headers=headers,
        json={
            "journal_code": "AC",
            "periode": periode,
            "date_ecriture": "2026-08-12",
            "libelle": "Achat filtre AC",
            "piece_ref": "AC-802",
            "lignes": [
                {"compte_pcg": "606000", "debit": "300.00", "credit": "0.00"},
                {"compte_pcg": "401000", "debit": "0.00", "credit": "300.00"},
            ],
        },
    )
    assert r_ac.status_code == 201
    assert (
        client.post(
            f"/organisations/{org_id}/ecritures/{r_ac.json()['id']}/valider",
            headers=headers,
        ).status_code
        == 200
    )

    # JSON filtré sur VE
    r_json = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "journal_code": "ve", "format": "json"},
    )
    assert r_json.status_code == 200
    data = r_json.json()
    assert data["journal_code"] == "VE"
    comptes = [c["compte_pcg"] for c in data["comptes"]]
    assert comptes == ["411000", "706000"]

    # CSV filtré sur AC
    r_csv = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "journal_code": "AC", "format": "csv"},
    )
    assert r_csv.status_code == 200
    assert "_AC.csv" in r_csv.headers["content-disposition"]
    body = r_csv.content.decode("utf-8-sig")
    assert "AC-802" in body
    assert "VE-801" not in body

    # Journal invalide -> 400
    r_ko = client.get(
        f"/organisations/{org_id}/grand-livre",
        params={"periode": periode, "journal_code": "XX"},
    )
    assert r_ko.status_code == 400
