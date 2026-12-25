from uuid import uuid4

from app.core.audit.verifier import verifier_chaine_audit
from app.modules.tenancy_mandates.domain import (
    InitiateurMandat,
    JournalAuditAppendOnly,
    NiveauAccesMandat,
    calculer_hash_audit,
)
from app.modules.tenancy_mandates.service import TenancyMandateService


def test_verifier_chaine_audit_valide_puis_detecte_alteration() -> None:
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

    valide, erreur = verifier_chaine_audit(journal._entrees)
    assert valide is True
    assert erreur is None

    entree = journal._entrees[-1]
    journal._entrees[-1] = type(entree)(
        id=entree.id,
        organization_id=entree.organization_id,
        cabinet_id=entree.cabinet_id,
        acteur_id=entree.acteur_id,
        action=entree.action,
        cible_type=entree.cible_type,
        cible_id=entree.cible_id,
        avant_etat=entree.avant_etat,
        apres_etat={"altéré": True},
        horodatage_utc=entree.horodatage_utc,
        hash_precedent=entree.hash_precedent,
        hash_chainage=calculer_hash_audit(
            entree_id=entree.id,
            organization_id=entree.organization_id,
            cabinet_id=entree.cabinet_id,
            acteur_id=entree.acteur_id,
            action=entree.action,
            cible_type=entree.cible_type,
            cible_id=entree.cible_id,
            avant_etat=entree.avant_etat,
            apres_etat={"altéré": True},
            horodatage_utc=entree.horodatage_utc,
            hash_precedent=entree.hash_precedent,
        ),
    )
    # Simule une modification de contenu après calcul sans recalculer le chaînage suivant
    journal._entrees[-1] = type(entree)(
        id=entree.id,
        organization_id=entree.organization_id,
        cabinet_id=entree.cabinet_id,
        acteur_id=entree.acteur_id,
        action=entree.action,
        cible_type=entree.cible_type,
        cible_id=entree.cible_id,
        avant_etat=entree.avant_etat,
        apres_etat={"altéré": True},
        horodatage_utc=entree.horodatage_utc,
        hash_precedent=entree.hash_precedent,
        hash_chainage=entree.hash_chainage,
    )

    valide_apres, erreur_apres = verifier_chaine_audit(journal._entrees)
    assert valide_apres is False
    assert erreur_apres is not None