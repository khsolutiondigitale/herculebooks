from decimal import Decimal
import random
from uuid import uuid4

from fastapi.testclient import TestClient

import psycopg

from app.api import main as api_main
from app.api.main import app

_conn = psycopg.connect(api_main._database_url, autocommit=True)
_pile_test = api_main._construire_pile(_conn)
_service = _pile_test.service
_journal_audit = api_main.PostgresAuditJournal(conn=_conn, table_name='journal_audit')
from app.modules.tenancy_mandates.siret_pricing import RegimeTva


def _siret_aleatoire() -> str:
    return f"{random.randint(100000000, 999999999)}00047"


def test_emission_facture_201_idempotence_et_lecture() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Facturation OK Test",
        acteur_id=acteur,
        ca_annuel_ht=Decimal("400000"),
        nb_salaries=3,
        regime_tva=RegimeTva.AVEC_TVA,
    )

    headers = {
        "X-Actor-Id": str(acteur),
        "X-Organization-Id": str(org.id),
    }
    periode = "2026-12"

    r1 = client.post(
        f"/organisations/{org.id}/factures/{periode}/emettre",
        headers=headers,
    )
    assert r1.status_code == 201
    f1 = r1.json()
    assert f1["montant_ht"] == "180.00"
    assert f1["taux_tva"] == "0.2000"
    assert f1["montant_tva"] == "36.00"
    assert f1["montant_ttc"] == "216.00"

    # Idempotence : même facture retournée sur la même période
    r2 = client.post(
        f"/organisations/{org.id}/factures/{periode}/emettre",
        headers=headers,
    )
    assert r2.status_code == 201
    assert r2.json()["id"] == f1["id"]

    r_get = client.get(f"/organisations/{org.id}/factures/{periode}")
    assert r_get.status_code == 200
    assert r_get.json()["id"] == f1["id"]

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None


def test_facturation_423_sur_incoherence_tva() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Facturation Bloquée Test",
        acteur_id=acteur,
        ca_annuel_ht=Decimal("120000"),
        nb_salaries=1,
        regime_tva=RegimeTva.SANS_TVA,
    )

    resp = client.post(
        f"/organisations/{org.id}/factures/2026-12/emettre",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Organization-Id": str(org.id),
        },
    )
    assert resp.status_code == 423


def test_webhook_payment_failed_gele_423_deduplique_et_retablit() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Webhook Paiement Test",
        acteur_id=acteur,
        ca_annuel_ht=Decimal("50000"),
        nb_salaries=0,
        regime_tva=RegimeTva.SANS_TVA,
    )

    headers_org = {
        "X-Actor-Id": str(acteur),
        "X-Organization-Id": str(org.id),
    }
    headers_wh = {"X-Actor-Id": str(acteur)}

    event_fail = f"evt_fail_{uuid4()}"
    r_fail = client.post(
        "/webhooks/paiement",
        headers=headers_wh,
        json={
            "event_id": event_fail,
            "organization_id": str(org.id),
            "type_evenement": "invoice.payment_failed",
            "reference_externe": "in_test_001",
        },
    )
    assert r_fail.status_code == 200
    body_fail = r_fail.json()
    assert body_fail["statut_abonnement"] == "impaye_suspendu"
    assert body_fail["statut_dossier"] == "lecture_gel_ecriture"
    assert body_fail["deja_traite"] is False

    # Rejeu du même event_id -> dédupliqué
    r_replay = client.post(
        "/webhooks/paiement",
        headers=headers_wh,
        json={
            "event_id": event_fail,
            "organization_id": str(org.id),
            "type_evenement": "invoice.payment_failed",
            "reference_externe": "in_test_001",
        },
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["deja_traite"] is True

    # Écriture dossier bloquée en 423, lecture maintenue en 200
    assert client.get(f"/organisations/{org.id}/dossier", headers=headers_org).status_code == 200
    assert client.post(f"/organisations/{org.id}/dossier", headers=headers_org).status_code == 423

    # Régularisation via invoice.paid -> déblocage écriture 200
    r_paid = client.post(
        "/webhooks/paiement",
        headers=headers_wh,
        json={
            "event_id": f"evt_paid_{uuid4()}",
            "organization_id": str(org.id),
            "type_evenement": "invoice.paid",
            "reference_externe": "in_test_001",
        },
    )
    assert r_paid.status_code == 200
    assert r_paid.json()["statut_abonnement"] == "actif"
    assert client.post(f"/organisations/{org.id}/dossier", headers=headers_org).status_code == 200

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None