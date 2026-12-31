from datetime import datetime, timedelta, timezone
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
from app.modules.tenancy_mandates.siret_pricing import RegimeTva, StatutTarification


def _siret_aleatoire() -> str:
    return f"{random.randint(100000000, 999999999)}00047"


def test_patch_profil_tarifaire_complete_et_audite() -> None:
    client = TestClient(app)
    acteur = uuid4()
    siret = _siret_aleatoire()

    # 1. Création avec données manquantes -> COMPLEMENT_REQUIS + repli 50 €
    org = _service.creer_organisation(
        siret=siret,
        raison_sociale="Atelier Incomplet Test",
        acteur_id=acteur,
    )
    initial = _service.dernier_resultat_tarifaire[org.id]
    assert initial.statut_tarif == StatutTarification.COMPLEMENT_REQUIS
    assert initial.tarif_mensuel_ht == Decimal("50.00")

    # 2. Complétion via PATCH /organisations/{id}/profil-tarifaire
    resp = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Organization-Id": str(org.id),
        },
        json={
            "ca_annuel_ht": "400000",
            "nb_salaries": 3,
            "regime_tva": "AVEC_TVA",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["statut_tarif"] == "TARIF_VERROUILLE"
    assert body["tarif_mensuel_ht"] == "180.00"
    assert body["champs_manquants"] == []

    # 3. Vérification audit & chaîne SHA-256
    entrees = _journal_audit.lister_entrees_organisation(org.id)
    actions = [e["action"] for e in entrees]
    assert "ABONNEMENT_TARIF_CALCULE" in actions
    assert "ABONNEMENT_PROFIL_COMPLETE" in actions

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None


def test_incoherence_tva_gele_ecriture_423_puis_debloque_apres_patch() -> None:
    client = TestClient(app)
    acteur = uuid4()
    siret = _siret_aleatoire()

    # CA 120 000 € (> 85k) déclaré SANS_TVA -> EN_ATTENTE_VALIDATION
    org = _service.creer_organisation(
        siret=siret,
        raison_sociale="Incoherence TVA Test",
        acteur_id=acteur,
        ca_annuel_ht=Decimal("120000"),
        nb_salaries=1,
        regime_tva=RegimeTva.SANS_TVA,
    )
    assert (
        _service.dernier_resultat_tarifaire[org.id].statut_tarif
        == StatutTarification.EN_ATTENTE_VALIDATION
    )

    headers = {
        "X-Actor-Id": str(acteur),
        "X-Organization-Id": str(org.id),
    }

    # Lecture autorisée (200), écriture bloquée (423 Locked)
    r_get = client.get(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_get.status_code == 200

    r_post_bloque = client.post(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_post_bloque.status_code == 423

    # Régularisation du régime TVA via PATCH -> débloque l'écriture (200)
    r_patch = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers=headers,
        json={"regime_tva": "AVEC_TVA"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["statut_tarif"] == "TARIF_VERROUILLE"

    r_post_ok = client.post(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_post_ok.status_code == 200


def test_expiration_grace_7j_gele_423_puis_debloque_apres_patch() -> None:
    client = TestClient(app)
    acteur = uuid4()
    siret = _siret_aleatoire()

    # 1. Création incomplète -> COMPLEMENT_REQUIS + date_expiration_grace active
    org = _service.creer_organisation(
        siret=siret,
        raison_sociale="Client Grace 7j Test",
        acteur_id=acteur,
    )

    headers = {
        "X-Actor-Id": str(acteur),
        "X-Organization-Id": str(org.id),
    }

    # Avant expiration : écriture autorisée (200)
    r_avant = client.post(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_avant.status_code == 200

    # 2. Forcer date_expiration_grace dans le passé (-1 jour) en base
    passe = datetime.now(timezone.utc) - timedelta(days=1)
    with _conn.cursor() as cur:
        cur.execute(
            """
            UPDATE profils_tarifaires
            SET date_expiration_grace = %s
            WHERE organization_id = %s
            """,
            (passe, org.id),
        )

    r_etat_expire = client.get(f"/organisations/{org.id}/profil-tarifaire", headers=headers)
    assert r_etat_expire.status_code == 200
    assert r_etat_expire.json()["grace_expiree"] is True

    # 3. Lecture OK (200), écriture bloquée (423 Locked)
    r_get = client.get(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_get.status_code == 200

    r_post_bloque = client.post(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_post_bloque.status_code == 423

    # 4. Régularisation via PATCH -> statut TARIF_VERROUILLE, grace levée, écriture 200
    r_patch = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers=headers,
        json={
            "ca_annuel_ht": "400000",
            "nb_salaries": 3,
            "regime_tva": "AVEC_TVA",
        },
    )
    assert r_patch.status_code == 200
    body_patch = r_patch.json()
    assert body_patch["statut_tarif"] == "TARIF_VERROUILLE"
    assert body_patch["date_expiration_grace"] is None
    assert body_patch["grace_expiree"] is False

    r_post_ok = client.post(f"/organisations/{org.id}/dossier", headers=headers)
    assert r_post_ok.status_code == 200

    # 5. Vérification de la chaîne d'audit SHA-256
    entrees = _journal_audit.lister_entrees_organisation(org.id)
    actions = [e["action"] for e in entrees]
    assert "ABONNEMENT_TARIF_CALCULE" in actions
    assert "ABONNEMENT_PROFIL_COMPLETE" in actions

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None


def test_get_profil_tarifaire_403_discordant_et_404_inconnu() -> None:
    client = TestClient(app)
    acteur = uuid4()
    siret = _siret_aleatoire()

    org = _service.creer_organisation(
        siret=siret,
        raison_sociale="Client GET Controle Test",
        acteur_id=acteur,
    )

    # 1. X-Organization-Id discordant -> 403 Forbidden
    r_403 = client.get(
        f"/organisations/{org.id}/profil-tarifaire",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Organization-Id": str(uuid4()),
        },
    )
    assert r_403.status_code == 403

    # 2. UUID inexistant -> 404 Not Found
    r_404 = client.get(
        f"/organisations/{uuid4()}/profil-tarifaire",
        headers={"X-Actor-Id": str(acteur)},
    )
    assert r_404.status_code == 404