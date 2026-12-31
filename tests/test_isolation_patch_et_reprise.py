from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import random
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg

import psycopg

from app.api import main as api_main
from app.api.main import app

_conn = psycopg.connect(api_main._database_url, autocommit=True)
_pile_test = api_main._construire_pile(_conn)
_service = _pile_test.service
_journal_audit = api_main.PostgresAuditJournal(conn=_conn, table_name='journal_audit')
from app.modules.tenancy_mandates.domain import (
    DossierGelEcritureError,
    InitiateurMandat,
    NiveauAccesMandat,
)
from app.modules.tenancy_mandates.postgres_profil_tarifaire import (
    PostgresProfilTarifaireStore,
)
from app.modules.tenancy_mandates.postgres_repository import PostgresMandateRepository
from app.modules.tenancy_mandates.service import TenancyMandateService
from app.modules.tenancy_mandates.siret_pricing import RegimeTva


def _siret_aleatoire() -> str:
    return f"{random.randint(100000000, 999999999)}00047"


def test_patch_profil_tarifaire_401_sans_acteur() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Org 401 Test",
        acteur_id=acteur,
    )

    resp = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        json={"nb_salaries": 2},
    )
    assert resp.status_code == 401


def test_patch_profil_tarifaire_403_cabinet_sans_mandat_ecriture() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Org Isolation Cabinet Test",
        acteur_id=acteur,
    )

    # Cabinet sans aucun mandat sur l'organisation -> 403
    cabinet_tiers = _service.creer_cabinet(
        nom="Cabinet Tiers",
        siren=f"{random.randint(100000000, 999999999)}",
        acteur_id=acteur,
    )
    r_tiers = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Cabinet-Id": str(cabinet_tiers.id),
        },
        json={"nb_salaries": 4},
    )
    assert r_tiers.status_code == 403

    # Cabinet avec mandat LECTURE_SEULE actif -> 403 sur PATCH
    cabinet_ro = _service.creer_cabinet(
        nom="Cabinet Lecture Seule",
        siren=f"{random.randint(100000000, 999999999)}",
        acteur_id=acteur,
    )
    mandat_ro = _service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet_ro.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_SEULE,
        acteur_id=acteur,
    )
    _service.activer_mandat(mandat_id=mandat_ro.id, acteur_id=acteur)

    r_ro = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Cabinet-Id": str(cabinet_ro.id),
        },
        json={"nb_salaries": 5},
    )
    assert r_ro.status_code == 403


def test_patch_profil_tarifaire_403_organisation_discordante() -> None:
    client = TestClient(app)
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Org Discordante Test",
        acteur_id=acteur,
    )

    resp = client.patch(
        f"/organisations/{org.id}/profil-tarifaire",
        headers={
            "X-Actor-Id": str(acteur),
            "X-Organization-Id": str(uuid4()),
        },
        json={"regime_tva": "AVEC_TVA"},
    )
    assert resp.status_code == 403


def test_reprise_apres_redemarrage_service_et_gel_grace_expiree() -> None:
    acteur = uuid4()
    org = _service.creer_organisation(
        siret=_siret_aleatoire(),
        raison_sociale="Org Restart Test",
        acteur_id=acteur,
    )
    _service.completer_profil_tarifaire(
        organization_id=org.id,
        acteur_id=acteur,
        ca_annuel_ht=Decimal("120000"),
        nb_salaries=1,
        regime_tva=RegimeTva.SANS_TVA,
    )

    # Simulation d'un redémarrage : nouveau service + nouveau store sur connexion fraîche
    database_url = os.environ.get("DATABASE_URL")
    assert database_url
    with psycopg.connect(database_url, autocommit=True) as conn_fresh:
        store_fresh = PostgresProfilTarifaireStore(conn=conn_fresh, delai_grace_jours=7)
        repo_fresh = PostgresMandateRepository(conn=conn_fresh)
        service_fresh = TenancyMandateService(
            audit=_service.audit,
            repository=repo_fresh,
            profil_tarifaire_store=store_fresh,
        )

        # Incohérence TVA persistée -> gel écriture dès le démarrage
        try:
            service_fresh.verifier_droit_ecriture_client(organization_id=org.id)
            raise AssertionError("DossierGelEcritureError attendu sur incohérence TVA.")
        except DossierGelEcritureError:
            pass

        # Régularisation puis forçage expiration de grâce dans le passé
        service_fresh.completer_profil_tarifaire(
            organization_id=org.id,
            acteur_id=acteur,
            ca_annuel_ht=Decimal("50000"),
            nb_salaries=0,
            regime_tva=RegimeTva.SANS_TVA,
        )
        # Remet un profil incomplet expiré via SQL
        passe = datetime.now(timezone.utc) - timedelta(days=8)
        with _conn.cursor() as cur:
            cur.execute(
                """
                UPDATE profils_tarifaires
                SET statut_tarif = 'COMPLEMENT_REQUIS',
                    date_expiration_grace = %s
                WHERE organization_id = %s
                """,
                (passe, org.id),
            )

        try:
            service_fresh.verifier_droit_ecriture_client(organization_id=org.id)
            raise AssertionError("DossierGelEcritureError attendu sur grâce expirée.")
        except DossierGelEcritureError:
            pass

    ok, err = _journal_audit.verifier_chaine_organisation(org.id)
    assert ok is True and err is None