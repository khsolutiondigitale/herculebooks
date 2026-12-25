from uuid import uuid4
import pytest

from app.modules.tenancy_mandates.domain import (
    DossierGelEcritureError,
    InitiateurMandat,
    IsolationViolationError,
    JournalAuditAppendOnly,
    MandatConflictError,
    NiveauAccesMandat,
    StatutAbonnement,
    StatutDossier,
    calculer_hash_audit,
)
from app.modules.tenancy_mandates.service import TenancyMandateService


def test_unicite_mandat_actif_ecriture_et_gel_dossier() -> None:
    journal = JournalAuditAppendOnly()
    service = TenancyMandateService(audit=journal)
    acteur = uuid4()

    cabinet_a = service.creer_cabinet(nom="Cabinet Alpha", siren="123456789", acteur_id=acteur)
    cabinet_b = service.creer_cabinet(nom="Cabinet Beta", siren="987654321", acteur_id=acteur)
    org = service.creer_organisation(
        siret="12345678900011",
        raison_sociale="Client SAS",
        acteur_id=acteur,
    )

    mandat_a = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet_a.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    service.activer_mandat(mandat_id=mandat_a.id, acteur_id=acteur)

    mandat_b = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet_b.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    with pytest.raises(MandatConflictError):
        service.activer_mandat(mandat_id=mandat_b.id, acteur_id=acteur)

    service.verifier_mandat_cabinet(
        organization_id=org.id,
        cabinet_id=cabinet_a.id,
        exiger_ecriture=True,
    )
    with pytest.raises(IsolationViolationError):
        service.verifier_mandat_cabinet(
            organization_id=org.id,
            cabinet_id=cabinet_b.id,
            exiger_ecriture=True,
        )

    org_gelee = service.changer_statut_abonnement(
        organization_id=org.id,
        nouveau_statut=StatutAbonnement.IMPAYE_SUSPENDU,
        acteur_id=acteur,
    )
    assert org_gelee.statut_dossier == StatutDossier.LECTURE_GEL_ECRITURE
    with pytest.raises(DossierGelEcritureError):
        service.verifier_droit_ecriture_client(organization_id=org.id)

    assert len(journal._entrees) >= 5
    for idx in range(1, len(journal._entrees)):
        assert journal._entrees[idx].hash_precedent == journal._entrees[idx - 1].hash_chainage


def test_revocation_mandat_et_detection_alteration_audit() -> None:
    journal = JournalAuditAppendOnly()
    service = TenancyMandateService(audit=journal)
    acteur = uuid4()

    cabinet = service.creer_cabinet(nom="Cabinet Alpha", siren="123456789", acteur_id=acteur)
    org = service.creer_organisation(
        siret="12345678900011",
        raison_sociale="Client SAS",
        acteur_id=acteur,
    )

    mandat = service.inviter_mandat(
        organization_id=org.id,
        cabinet_id=cabinet.id,
        initiateur=InitiateurMandat.CLIENT,
        niveau_acces=NiveauAccesMandat.LECTURE_ECRITURE,
        acteur_id=acteur,
    )
    service.activer_mandat(mandat_id=mandat.id, acteur_id=acteur)

    revoque = service.revoquer_mandat(mandat_id=mandat.id, acteur_id=acteur)
    assert revoque.statut_mandat.value == "revoque"
    with pytest.raises(IsolationViolationError):
        service.verifier_mandat_cabinet(organization_id=org.id, cabinet_id=cabinet.id)

    # Simulation d'altération d'une entrée du journal (remplacement direct de la liste)
    entree_modifiee = journal._entrees[-1]
    journal._entrees[-1] = type(entree_modifiee)(
        id=entree_modifiee.id,
        organization_id=entree_modifiee.organization_id,
        cabinet_id=entree_modifiee.cabinet_id,
        acteur_id=entree_modifiee.acteur_id,
        action=entree_modifiee.action,
        cible_type=entree_modifiee.cible_type,
        cible_id=entree_modifiee.cible_id,
        avant_etat=entree_modifiee.avant_etat,
        apres_etat={"statut": "altéré"},
        horodatage_utc=entree_modifiee.horodatage_utc,
        hash_precedent=entree_modifiee.hash_precedent,
        hash_chainage=entree_modifiee.hash_chainage,
    )

    dernier = journal._entrees[-1]
    hash_attendu = calculer_hash_audit(
        entree_id=dernier.id,
        organization_id=dernier.organization_id,
        cabinet_id=dernier.cabinet_id,
        acteur_id=dernier.acteur_id,
        action=dernier.action,
        cible_type=dernier.cible_type,
        cible_id=dernier.cible_id,
        avant_etat=dernier.avant_etat,
        apres_etat=dernier.apres_etat,
        horodatage_utc=dernier.horodatage_utc,
        hash_precedent=dernier.hash_precedent,
    )
    assert dernier.hash_chainage != hash_attendu